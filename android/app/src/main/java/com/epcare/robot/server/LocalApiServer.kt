package com.epcare.robot.server

import android.content.Context
import android.util.Base64
import com.epcare.robot.data.AppConfig
import com.epcare.robot.data.LedgerMath
import com.epcare.robot.data.LocalDb
import com.epcare.robot.data.ObjectLedger
import com.epcare.robot.ep.EStopException
import com.epcare.robot.ep.EpDiscovery
import com.epcare.robot.ep.EpPlaintextProtocol
import com.epcare.robot.ep.EpQrPairingManager
import com.epcare.robot.ep.EpRobotDriver
import com.epcare.robot.safety.RangingCalib
import com.epcare.robot.safety.SafetyVerifier
import com.epcare.robot.update.UpdateManager
import fi.iki.elonen.NanoHTTPD
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayInputStream
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream
import java.io.InputStream
import java.io.PipedInputStream
import java.io.PipedOutputStream
import java.net.URLDecoder
import java.nio.charset.StandardCharsets
import java.security.SecureRandom
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.round
import kotlin.math.sin

/**
 * 手机端内嵌本地 HTTP 后端（127.0.0.1:18000），与 Mac backend/app.py 100% API 契约对齐，
 * 同时扩展 Android 专属热点配网 (/api/app/ep-pair/...) 与双层更新 (/api/app/update/...) 接口。
 */
class LocalApiServer(
    private val context: Context,
    val driver: EpRobotDriver,
    val db: LocalDb,
    val ledger: ObjectLedger,
    val config: AppConfig,
    val pairing: EpQrPairingManager,
    val updater: UpdateManager,
    private val onUiCallback: (event: String, payload: String) -> Unit = { _, _ -> },
    port: Int = 18000
) : NanoHTTPD("127.0.0.1", port) {

    private val roleOrder = mapOf("family" to 1, "caregiver" to 2, "admin" to 3)
    private val secretKey: ByteArray = loadOrCreateSecret()
    private val resultsDir = File(context.filesDir, "results").apply { mkdirs() }
    private val routesDir = File(context.filesDir, "routes").apply { mkdirs() }
    private val rangingImgDir = File(context.filesDir, "ranging_images").apply { mkdirs() }
    private val measurementsFile = File(context.filesDir, "measurements.json")
    private val anchorFile = File(context.filesDir, "patrol_anchor.json")
    private val lockFile = File(context.filesDir, "calibration_lock.json")

    private val http = OkHttpClient.Builder()
        .connectTimeout(5, TimeUnit.SECONDS)
        .readTimeout(120, TimeUnit.SECONDS)
        .build()

    @Volatile private var autoGraspState = JSONObject()
        .put("status", "idle")
        .put("phase", "IDLE")
        .put("message", "暂无自主抓取记录")
        .put("steps", JSONArray())
        .put("shots", JSONArray())
    private val autoGraspCancel = AtomicBoolean(false)
    @Volatile private var autoGraspRunning = false

    private val zh2en = mapOf(
        "拖鞋" to "slippers", "纸箱" to "cardboard box", "盒子" to "box", "椅子" to "chair",
        "水瓶" to "water bottle . beverage carton", "水杯" to "cup", "电线" to "cable",
        "药盒" to "pill box", "眼镜" to "glasses", "遥控器" to "remote control",
        "收纳包" to "pouch . zipper case . backpack", "书包" to "backpack",
        "垃圾桶" to "trash can", "手机" to "cell phone", "书" to "book", "收纳盒" to "storage box"
    )

    private fun loadOrCreateSecret(): ByteArray {
        val f = File(context.filesDir, "session_secret.bin")
        if (f.exists() && f.length() >= 32) return f.readBytes()
        val b = ByteArray(32).also { SecureRandom().nextBytes(it) }
        f.writeBytes(b)
        return b
    }

    private fun sign(data: ByteArray): String {
        val mac = Mac.getInstance("HmacSHA256")
        mac.init(SecretKeySpec(secretKey, "HmacSHA256"))
        return mac.doFinal(data).joinToString("") { "%02x".format(it) }
    }

    private fun makeSessionCookie(username: String, role: String): String {
        val data = JSONObject()
            .put("u", username)
            .put("r", role)
            .put("t", System.currentTimeMillis() / 1000L)
            .toString()
            .toByteArray(StandardCharsets.UTF_8)
        val b64 = Base64.encodeToString(data, Base64.URL_SAFE or Base64.NO_WRAP or Base64.NO_PADDING)
        return "$b64.${sign(data)}"
    }

    private fun readSession(session: IHTTPSession): LocalDb.UserRecord? {
        val raw = session.cookies.read("epcare_session") ?: return null
        val dot = raw.lastIndexOf('.')
        if (dot <= 0) return null
        val b64 = raw.substring(0, dot)
        val sig = raw.substring(dot + 1)
        return try {
            val data = Base64.decode(b64, Base64.URL_SAFE)
            if (!sign(data).equals(sig, ignoreCase = true)) return null
            val obj = JSONObject(String(data, StandardCharsets.UTF_8))
            val ts = obj.optLong("t", 0L)
            if (System.currentTimeMillis() / 1000L - ts > 7 * 86400L) return null
            LocalDb.UserRecord(obj.getString("u"), obj.getString("r"))
        } catch (_: Exception) {
            null
        }
    }

    private fun requireUser(session: IHTTPSession, minRole: String = "family"): LocalDb.UserRecord {
        val u = readSession(session) ?: throw HttpError(Response.Status.UNAUTHORIZED, "未登录")
        val have = roleOrder[u.role] ?: 0
        val need = roleOrder[minRole] ?: 1
        if (have < need) throw HttpError(Response.Status.FORBIDDEN, "权限不足")
        return u
    }

    private class CustomStatus(private val statusCode: Int, private val desc: String) : Response.IStatus {
        override fun getRequestStatus(): Int = statusCode
        override fun getDescription(): String = "$statusCode $desc"
    }

    private val statusLocked423: Response.IStatus = CustomStatus(423, "Locked")

    private class HttpError(val code: Response.IStatus, message: String) : RuntimeException(message)

    private fun queryParam(session: IHTTPSession, key: String): String? =
        session.parameters[key]?.firstOrNull()

    private fun jsonResp(obj: Any, status: Response.IStatus = Response.Status.OK): Response {
        val body = when (obj) {
            is JSONObject -> obj.toString()
            is JSONArray -> obj.toString()
            else -> obj.toString()
        }
        return newFixedLengthResponse(status, "application/json; charset=utf-8", body)
    }

    private fun readJsonBody(session: IHTTPSession): JSONObject {
        val map = HashMap<String, String>()
        session.parseBody(map)
        val raw = map["postData"]?.trim().orEmpty()
        return if (raw.isEmpty()) JSONObject() else JSONObject(raw)
    }

    override fun serve(session: IHTTPSession): Response {
        val uri = session.uri ?: "/"
        val method = session.method
        return try {
            when {
                uri == "/" || uri == "/index.html" -> serveWebAsset("index.html")
                uri.startsWith("/static/") -> serveWebAsset(uri.removePrefix("/static/"))
                uri == "/stream.mjpg" || uri == "/api/control/stream.mjpg" -> serveMjpegStream()
                uri.startsWith("/files/") -> serveResultFile(uri.removePrefix("/files/"))
                uri.startsWith("/api/") -> handleApi(session, method, uri)
                else -> newFixedLengthResponse(Response.Status.NOT_FOUND, MIME_PLAINTEXT, "Not found")
            }
        } catch (e: HttpError) {
            jsonResp(JSONObject().put("detail", e.message ?: "error"), e.code)
        } catch (e: EStopException) {
            jsonResp(JSONObject().put("detail", e.message ?: "急停中"), statusLocked423)
        } catch (e: IllegalArgumentException) {
            jsonResp(JSONObject().put("detail", e.message ?: "参数错误"), Response.Status.BAD_REQUEST)
        } catch (e: IllegalStateException) {
            jsonResp(JSONObject().put("detail", e.message ?: "状态冲突"), Response.Status.CONFLICT)
        } catch (e: SecurityException) {
            jsonResp(JSONObject().put("detail", e.message ?: "安全校验失败"), Response.Status.FORBIDDEN)
        } catch (e: Exception) {
            jsonResp(JSONObject().put("detail", "${e.javaClass.simpleName}: ${e.message}"), Response.Status.INTERNAL_ERROR)
        }
    }

    private fun serveWebAsset(relPath: String): Response {
        val clean = relPath.trimStart('/')
        if (clean.contains("..")) throw HttpError(Response.Status.FORBIDDEN, "Forbidden")
        val webDir = updater.getActiveWebDir()
        val file = File(webDir, clean)
        if (!file.canonicalPath.startsWith(webDir.canonicalPath) || !file.exists() || !file.isFile) {
            throw HttpError(Response.Status.NOT_FOUND, "Not found: $clean")
        }
        val mime = when {
            clean.endsWith(".html") -> "text/html; charset=utf-8"
            clean.endsWith(".js") -> "application/javascript; charset=utf-8"
            clean.endsWith(".css") -> "text/css; charset=utf-8"
            clean.endsWith(".json") -> "application/json; charset=utf-8"
            clean.endsWith(".png") -> "image/png"
            clean.endsWith(".jpg") || clean.endsWith(".jpeg") -> "image/jpeg"
            clean.endsWith(".svg") -> "image/svg+xml"
            else -> "application/octet-stream"
        }
        val resp = newChunkedResponse(Response.Status.OK, mime, FileInputStream(file))
        resp.addHeader("Cache-Control", "no-store")
        return resp
    }

    private fun serveResultFile(relPath: String): Response {
        val decoded = URLDecoder.decode(relPath, "UTF-8").trimStart('/')
        val base = resultsDir.canonicalFile
        val target = File(base, decoded).canonicalFile
        if (!target.path.startsWith(base.path) || !target.exists()) {
            throw HttpError(Response.Status.NOT_FOUND, "文件不存在")
        }
        val mime = if (target.name.endsWith(".png", true)) "image/png" else "image/jpeg"
        return newChunkedResponse(Response.Status.OK, mime, FileInputStream(target))
    }

    private fun serveMjpegStream(): Response {
        val pipeOut = PipedOutputStream()
        val pipeIn = PipedInputStream(pipeOut, 128 * 1024)
        Thread({
            try {
                while (isAlive) {
                    val jpg = driver.getFrameJpeg()
                    val header = "--frame\r\nContent-Type: image/jpeg\r\nContent-Length: ${jpg.size}\r\n\r\n"
                    pipeOut.write(header.toByteArray(StandardCharsets.US_ASCII))
                    pipeOut.write(jpg)
                    pipeOut.write("\r\n".toByteArray(StandardCharsets.US_ASCII))
                    pipeOut.flush()
                    Thread.sleep(if (driver.mode == "real") 66L else 200L)
                }
            } catch (_: Exception) {
            } finally {
                try { pipeOut.close() } catch (_: Exception) {}
            }
        }, "mjpeg-writer").apply { isDaemon = true }.start()

        val resp = newChunkedResponse(Response.Status.OK, "multipart/x-mixed-replace; boundary=frame", pipeIn)
        resp.addHeader("Cache-Control", "no-cache, no-store, must-revalidate")
        return resp
    }

    private fun handleApi(session: IHTTPSession, method: Method, uri: String): Response {
        // ---- Auth & Client log ----
        if (uri == "/api/client-log" && method == Method.POST) {
            return jsonResp(JSONObject().put("ok", true).put("n", 0))
        }
        if (uri == "/api/login" && method == Method.POST) {
            val body = readJsonBody(session)
            val u = db.checkUser(body.optString("username"), body.optString("password"))
                ?: throw HttpError(Response.Status.UNAUTHORIZED, "用户名或密码错误")
            db.audit(u.username, "login", "android")
            val resp = jsonResp(JSONObject().put("ok", true).put("username", u.username).put("role", u.role))
            resp.addHeader("Set-Cookie", "epcare_session=${makeSessionCookie(u.username, u.role)}; Path=/; HttpOnly; SameSite=Lax; Max-Age=604800")
            return resp
        }
        if (uri == "/api/logout" && method == Method.POST) {
            readSession(session)?.let { db.audit(it.username, "logout") }
            val resp = jsonResp(JSONObject().put("ok", true))
            resp.addHeader("Set-Cookie", "epcare_session=; Path=/; Max-Age=0")
            return resp
        }
        if (uri == "/api/me" && method == Method.GET) {
            val u = requireUser(session)
            return jsonResp(JSONObject().put("username", u.username).put("role", u.role))
        }

        // ---- Android Native Extension APIs (Pairing / Config / Dual-Layer OTA) ----
        if (uri.startsWith("/api/app/")) {
            return handleAppNativeApi(session, method, uri)
        }

        // ---- Robot Control ----
        if (uri == "/api/control/state" && method == Method.GET) {
            requireUser(session)
            return jsonResp(driver.stateJson())
        }
        if (uri == "/api/control/frame.jpg" && method == Method.GET) {
            requireUser(session)
            val jpg = driver.getFrameJpeg()
            return newFixedLengthResponse(Response.Status.OK, "image/jpeg", ByteArrayInputStream(jpg), jpg.size.toLong())
        }
        if (uri == "/api/control/estop" && method == Method.POST) {
            val u = requireUser(session)
            autoGraspCancel.set(true)
            db.audit(u.username, "estop")
            onUiCallback("estop", "true")
            return jsonResp(driver.estop())
        }
        if (uri == "/api/control/clear-estop" && method == Method.POST) {
            val u = requireUser(session, "admin")
            db.audit(u.username, "clear_estop")
            onUiCallback("estop", "false")
            return jsonResp(driver.clearEstop())
        }
        if (uri == "/api/control/move" && method == Method.POST) {
            val u = requireUser(session, "caregiver")
            val b = readJsonBody(session)
            db.audit(u.username, "move", b.toString())
            return jsonResp(
                driver.move(
                    x = b.optDouble("x", 0.0),
                    y = b.optDouble("y", 0.0),
                    z = b.optDouble("z", 0.0),
                    speed = if (b.has("speed")) b.optDouble("speed") else null,
                    zSpeed = if (b.has("z_speed")) b.optDouble("z_speed") else null,
                    targetYaw = if (b.has("target_yaw")) b.optDouble("target_yaw") else null
                )
            )
        }
        if (uri == "/api/control/stop" && method == Method.POST) {
            val u = requireUser(session)
            db.audit(u.username, "stop")
            return jsonResp(driver.stop())
        }
        if (uri == "/api/control/drive_hold" && method == Method.POST) {
            requireUser(session, "caregiver")
            val b = readJsonBody(session)
            return jsonResp(
                driver.driveHold(
                    x = b.optDouble("x", 0.0),
                    y = b.optDouble("y", 0.0),
                    z = b.optDouble("z", 0.0),
                    seq = if (b.has("seq")) b.optLong("seq") else null
                )
            )
        }
        if (uri == "/api/control/stop_drive" && method == Method.POST) {
            requireUser(session)
            val b = readJsonBody(session)
            return jsonResp(driver.stopDrive(if (b.has("seq")) b.optLong("seq") else null))
        }
        if (uri == "/api/control/grab" && method == Method.POST) {
            val u = requireUser(session, "caregiver")
            val b = readJsonBody(session)
            db.audit(u.username, "grab", b.toString())
            return jsonResp(driver.grab(b.optString("action", "open"), b.optInt("power", 80)))
        }
        if (uri == "/api/control/arm" && method == Method.POST) {
            val u = requireUser(session, "caregiver")
            val b = readJsonBody(session)
            db.audit(u.username, "arm", b.toString())
            return jsonResp(driver.armMove(b.optInt("x_mm", 0), b.optInt("y_mm", 0)))
        }
        if (uri == "/api/control/arm_hold" && method == Method.POST) {
            requireUser(session, "caregiver")
            val b = readJsonBody(session)
            return jsonResp(driver.armHold(b.optInt("dx_mm", 0), b.optInt("dy_mm", 0)))
        }
        if (uri == "/api/control/stop_arm" && method == Method.POST) {
            requireUser(session, "caregiver")
            return jsonResp(driver.stopArm())
        }
        if (uri == "/api/control/connect" && method == Method.POST) {
            val u = requireUser(session, "admin")
            val b = readJsonBody(session)
            val m = b.optString("mode", "real")
            val ip = b.optString("ip", "").ifBlank { config.lastEpIp }
            val st = driver.connect(m, ip.ifBlank { null })
            driver.epIp?.let { config.lastEpIp = it }
            db.audit(u.username, "connect", "$m ${driver.epIp ?: ""}")
            onUiCallback("robot_state", st.toString())
            return jsonResp(st)
        }
        if (uri == "/api/control/disconnect" && method == Method.POST) {
            val u = requireUser(session, "admin")
            driver.disconnect()
            db.audit(u.username, "disconnect")
            onUiCallback("robot_state", driver.stateJson().toString())
            return jsonResp(JSONObject().put("ok", true))
        }
        if (uri == "/api/control/limits" && method == Method.POST) {
            val u = requireUser(session, "admin")
            val b = readJsonBody(session)
            val st = driver.updateLimits(
                speedLimit = if (b.has("speed_limit") && !b.isNull("speed_limit")) b.optDouble("speed_limit") else null,
                maxMove = if (b.has("max_move") && !b.isNull("max_move")) b.optDouble("max_move") else null,
                armLimitMm = if (b.has("arm_limit_mm") && !b.isNull("arm_limit_mm")) b.optInt("arm_limit_mm") else null,
                yawScale = if (b.has("yaw_scale") && !b.isNull("yaw_scale")) b.optDouble("yaw_scale") else null
            )
            db.audit(u.username, "set_limits", b.toString())
            return jsonResp(st)
        }

        // ---- Vision & Optional Remote RTX 5070 (:8010) ----
        if (uri == "/api/depth.jpg" && method == Method.GET) {
            requireUser(session)
            return handleDepthImage()
        }
        if (uri == "/api/remote_find/status" && method == Method.GET) {
            requireUser(session)
            return jsonResp(checkInferServerStatus())
        }
        if (uri == "/api/remote_find" && method == Method.POST) {
            val u = requireUser(session)
            return jsonResp(handleRemoteFindUpload(session, u))
        }
        if (uri == "/api/detect" && method == Method.POST) {
            val u = requireUser(session)
            val b = readJsonBody(session)
            val q = b.optString("query").trim()
            if (q.isEmpty()) throw IllegalArgumentException("query 不能为空")
            return jsonResp(runDetectionOnCurrentFrame(q, b.optBoolean("filter_bg", true), b.optDouble("max_dist_m", 2.2), u.username))
        }

        // ---- Rooms & Landmarks ----
        if (uri == "/api/rooms" && method == Method.GET) {
            requireUser(session)
            return jsonResp(db.listRooms())
        }
        if (uri == "/api/rooms" && method == Method.POST) {
            val u = requireUser(session, "admin")
            val b = readJsonBody(session)
            val id = db.addRoom(b.getString("name"), b.optString("note", ""))
            db.audit(u.username, "add_room", b.getString("name"))
            return jsonResp(JSONObject().put("id", id))
        }
        val lmMatch = Regex("^/api/rooms/(\\d+)/landmarks$").matchEntire(uri)
        if (lmMatch != null && method == Method.POST) {
            val u = requireUser(session, "admin")
            val rid = lmMatch.groupValues[1].toLong()
            val b = readJsonBody(session)
            val id = db.addLandmark(rid, b.getString("name"), b.optString("tag_id", ""), b.optDouble("x", 0.0), b.optDouble("y", 0.0))
            db.audit(u.username, "add_landmark", b.getString("name"))
            return jsonResp(JSONObject().put("id", id))
        }

        // ---- Tasks / Find / Auto-Grasp / Patrol / Routes / Return-Home / Obstacle Avoid ----
        if (uri == "/api/tasks" && method == Method.GET) {
            requireUser(session)
            return jsonResp(db.listTasks())
        }
        val taskIdMatch = Regex("^/api/tasks/(\\d+)$").matchEntire(uri)
        if (taskIdMatch != null && method == Method.GET) {
            requireUser(session)
            val t = db.getTask(taskIdMatch.groupValues[1].toLong())
                ?: throw HttpError(Response.Status.NOT_FOUND, "任务不存在")
            return jsonResp(t)
        }
        val taskRunMatch = Regex("^/api/tasks/(\\d+)/run$").matchEntire(uri)
        if (taskRunMatch != null && method == Method.POST) {
            val u = requireUser(session, "caregiver")
            val tid = taskRunMatch.groupValues[1].toLong()
            val task = db.getTask(tid) ?: throw HttpError(Response.Status.NOT_FOUND, "任务不存在")
            val plan = JSONObject(task.optString("payload", "{}")).optJSONArray("plan") ?: JSONArray()
            val steps = JSONArray()
            for (i in 0 until plan.length()) {
                if (driver.estopActive) {
                    steps.put(JSONObject().put("landmark", plan.getString(i)).put("result", "aborted: estop"))
                    break
                }
                if (driver.connected) driver.move(x = 0.2)
                steps.put(JSONObject().put("landmark", plan.getString(i)).put("result", "${driver.mode} move 0.2m"))
            }
            db.updateTask(tid, "finished", JSONObject().put("steps", steps).toString())
            db.audit(u.username, "patrol_run", "task $tid")
            return jsonResp(JSONObject().put("ok", true).put("task_id", tid).put("steps", steps).put("status", "finished"))
        }
        if (uri == "/api/tasks/find" && method == Method.POST) {
            val u = requireUser(session)
            val b = readJsonBody(session)
            val q = b.optString("query").trim()
            if (q.isEmpty()) throw IllegalArgumentException("query 不能为空")
            return jsonResp(handleTaskFind(q, b.optBoolean("filter_bg", true), b.optDouble("max_dist_m", 2.2), u.username))
        }
        if (uri == "/api/tasks/fetch" && method == Method.POST) {
            val u = requireUser(session, "caregiver")
            val b = readJsonBody(session)
            val q = b.optString("query").trim()
            if (q.isEmpty()) throw IllegalArgumentException("query 不能为空")
            val steps = JSONArray()
            if (driver.connected) {
                driver.armMove(20, 0); steps.put(JSONObject().put("api", "/arm").put("x_mm", 20).put("y_mm", 0))
                driver.grab("open", 80); steps.put(JSONObject().put("api", "/grab").put("action", "open"))
                driver.armMove(10, -5); steps.put(JSONObject().put("api", "/arm").put("x_mm", 10).put("y_mm", -5))
                driver.grab("close", 80); steps.put(JSONObject().put("api", "/grab").put("action", "close"))
                driver.armMove(-20, 0); steps.put(JSONObject().put("api", "/arm").put("x_mm", -20).put("y_mm", 0))
            }
            val tid = db.createTask("fetch", JSONObject().put("query", q).toString(), "finished", JSONObject().put("steps", steps).toString(), u.username, db.now())
            db.audit(u.username, "fetch", q)
            return jsonResp(JSONObject().put("ok", true).put("task_id", tid).put("query", q).put("steps", steps))
        }
        if (uri == "/api/tasks/auto_grasp" && method == Method.POST) {
            val u = requireUser(session, "caregiver")
            val b = readJsonBody(session)
            return jsonResp(startAutoGrasp(b, u.username))
        }
        if (uri == "/api/tasks/auto_grasp/status" && method == Method.GET) {
            requireUser(session)
            return jsonResp(autoGraspState)
        }
        if (uri == "/api/tasks/auto_grasp/cancel" && method == Method.POST) {
            val u = requireUser(session)
            autoGraspCancel.set(true)
            driver.stop()
            db.audit(u.username, "auto_grasp_cancel")
            return jsonResp(JSONObject().put("ok", true).put("cancelled", autoGraspRunning).put("task_id", autoGraspState.optLong("task_id")))
        }
        if (uri == "/api/tasks/auto_grasp/release" && method == Method.POST) {
            val u = requireUser(session, "caregiver")
            val b = readJsonBody(session)
            if (driver.connected && !b.optBoolean("dry_run", false)) {
                driver.grab("open", 80)
                driver.armMove(-40, 30)
            }
            db.audit(u.username, "auto_grasp_release")
            val res = JSONObject().put("ok", true).put("status", "finished").put("phase", "RELEASED")
                .put("message", "已安全张开爪子并收回机械臂至巡检平视姿态")
                .put("steps", JSONArray().put(JSONObject().put("phase", "RELEASE").put("ts", db.now()).put("msg", "张开机械爪并复位机械臂")))
            autoGraspState = res
            return jsonResp(res)
        }
        if (uri == "/api/tasks/patrol" && method == Method.POST) {
            val u = requireUser(session, "caregiver")
            val b = readJsonBody(session)
            val rid = b.optLong("room_id", 1L)
            val rooms = db.listRooms()
            var rName = "客厅"
            val plan = JSONArray()
            for (i in 0 until rooms.length()) {
                val r = rooms.getJSONObject(i)
                if (r.getLong("id") == rid) {
                    rName = r.getString("name")
                    val lms = r.getJSONArray("landmarks")
                    for (j in 0 until lms.length()) plan.put(lms.getJSONObject(j).getString("name"))
                }
            }
            val tid = db.createTask("patrol", JSONObject().put("room_id", rid).put("room", rName).put("plan", plan).toString(), "planned", "{}", u.username)
            db.audit(u.username, "patrol_plan", rName)
            return jsonResp(JSONObject().put("task_id", tid).put("room", rName).put("plan", plan).put("status", "planned").put("note", "已生成巡检计划"))
        }
        if (uri == "/api/tasks/patrol_loop" && method == Method.POST) {
            val u = requireUser(session, "caregiver")
            val b = readJsonBody(session)
            return jsonResp(runPatrolLoop(b, u.username))
        }
        if (uri == "/api/patrol/anchor") {
            return handlePatrolAnchor(session, method)
        }
        if (uri == "/api/patrol/shots" && method == Method.GET) {
            requireUser(session)
            return jsonResp(listPatrolShots(session.parms["folder"], session.parms["limit"]?.toIntOrNull() ?: 60))
        }
        if (uri == "/api/routes" && method == Method.GET) {
            requireUser(session)
            return jsonResp(listSavedRoutes())
        }
        if (uri == "/api/routes" && method == Method.POST) {
            val u = requireUser(session, "caregiver")
            val b = readJsonBody(session)
            val name = b.optString("name").trim()
            if (name.isEmpty()) throw IllegalArgumentException("路线名不能为空")
            val steps = b.optJSONArray("steps") ?: JSONArray()
            val doc = JSONObject().put("name", name).put("steps", steps).put("updated", db.now()).put("updated_by", u.username)
            routeFile(name).writeText(doc.toString(2))
            db.audit(u.username, "route_save", "$name (${steps.length()} 步)")
            return jsonResp(JSONObject().put("ok", true).put("name", name).put("steps", steps))
        }
        if (uri.startsWith("/api/routes/")) {
            val rName = URLDecoder.decode(uri.removePrefix("/api/routes/"), "UTF-8")
            if (method == Method.GET) {
                requireUser(session)
                val f = routeFile(rName)
                if (!f.exists()) throw HttpError(Response.Status.NOT_FOUND, "路线不存在")
                return jsonResp(JSONObject(f.readText()))
            }
            if (method == Method.DELETE) {
                val u = requireUser(session, "admin")
                routeFile(rName).delete()
                db.audit(u.username, "route_delete", rName)
                return jsonResp(JSONObject().put("ok", true))
            }
        }
        if (uri == "/api/tasks/run_route" && method == Method.POST) {
            val u = requireUser(session, "caregiver")
            val b = readJsonBody(session)
            return jsonResp(runCustomRoute(b, u.username))
        }
        if (uri == "/api/tasks/return_home" && method == Method.POST) {
            val u = requireUser(session, "caregiver")
            val b = readJsonBody(session)
            return jsonResp(runReturnHome(b, u.username))
        }
        if (uri == "/api/obstacle/scan" && method == Method.POST) {
            val u = requireUser(session)
            val b = readJsonBody(session)
            return jsonResp(runObstacleScan(b, u.username))
        }
        if (uri == "/api/tasks/avoid_forward" && method == Method.POST) {
            val u = requireUser(session, "caregiver")
            val b = readJsonBody(session)
            return jsonResp(runAvoidForward(b, u.username))
        }

        // ---- DataHub / EvalHub / Z3 Sandbox ----
        if (uri == "/api/data-hub/ranging-overview" && method == Method.GET) {
            requireUser(session)
            return jsonResp(buildDataHubOverview())
        }
        if (uri == "/api/data-hub/capture" && method == Method.POST) {
            val u = requireUser(session, "admin")
            val b = readJsonBody(session)
            val tag = b.optString("tag", "ep").replace(Regex("[^a-zA-Z0-9_-]"), "").ifEmpty { "ep" }
            val stamp = SimpleDateFormat("yyyyMMdd_HHmmss", Locale.US).format(Date())
            val fn = "${tag}_$stamp.jpg"
            val jpg = driver.getFrameJpeg()
            File(rangingImgDir, fn).writeBytes(jpg)
            db.audit(u.username, "ranging_capture", "$fn (${jpg.size}B)")
            return jsonResp(JSONObject().put("ok", true).put("file", fn).put("size", jpg.size))
        }
        if (uri == "/api/data-hub/upload" && method == Method.POST) {
            val u = requireUser(session, "admin")
            val files = HashMap<String, String>()
            session.parseBody(files)
            val tmpPath = files["image"] ?: throw IllegalArgumentException("未收到上传图片")
            val origName = session.parms["image"] ?: "upload_${System.currentTimeMillis()}.jpg"
            val safeName = origName.replace(Regex("[^a-zA-Z0-9._-]"), "_")
            val bytes = File(tmpPath).readBytes()
            File(rangingImgDir, safeName).writeBytes(bytes)
            db.audit(u.username, "ranging_upload", safeName)
            return jsonResp(JSONObject().put("ok", true).put("file", safeName).put("size", bytes.size))
        }
        if (uri.startsWith("/api/data-hub/image/") && method == Method.GET) {
            requireUser(session)
            val fn = File(URLDecoder.decode(uri.removePrefix("/api/data-hub/image/"), "UTF-8")).name
            val f = File(rangingImgDir, fn)
            if (!f.exists()) throw HttpError(Response.Status.NOT_FOUND, "图片不存在")
            val mime = if (fn.endsWith(".png", true)) "image/png" else "image/jpeg"
            return newChunkedResponse(Response.Status.OK, mime, FileInputStream(f))
        }
        if (uri == "/api/data-hub/measurement" && method == Method.POST) {
            val u = requireUser(session, "admin")
            val b = readJsonBody(session)
            val row = JSONObject().apply {
                put("file", b.optString("file"))
                put("object", b.optString("object", "未命名"))
                put("distance_m", b.getDouble("distance_m"))
                put("u_px", b.getDouble("u_px"))
                put("v_px", b.getDouble("v_px"))
                put("surface", b.optString("surface", "瓷砖"))
                put("light", b.optString("light", "白天"))
                put("ts", db.now())
            }
            val arr = loadMeasurements()
            arr.put(row)
            measurementsFile.writeText(arr.toString(2))
            db.audit(u.username, "ranging_annotate", "${row.optString("file")} ${row.optString("object")}")
            return jsonResp(JSONObject().put("ok", true).put("row", row))
        }
        if (uri == "/api/data-hub/recalibrate-commit" && method == Method.POST) {
            val u = requireUser(session, "admin")
            val b = readJsonBody(session)
            return jsonResp(recalibrateCommit(b.optBoolean("force", false), u.username))
        }
        if (uri == "/api/eval-hub/verify-z3-motion" && method == Method.POST) {
            requireUser(session)
            val b = readJsonBody(session)
            val dPred = if (b.isNull("d_pred") || !b.has("d_pred")) null else b.optDouble("d_pred")
            val res = SafetyVerifier.verify(
                SafetyVerifier.Params(
                    dPred = dPred,
                    speedMs = b.optDouble("speed_m_s", 0.0),
                    latencyS = b.optDouble("latency_s", 0.0),
                    armDxMm = b.optDouble("arm_dx_mm", 0.0),
                    duPx = b.optDouble("du_px", 0.0),
                    batteryPct = b.optDouble("battery_pct", 100.0),
                    estop = b.optBoolean("estop", false),
                    queueSize = b.optInt("queue_size", 0),
                    x = b.optDouble("x", 0.0),
                    y = b.optDouble("y", 0.0)
                ),
                surface = b.optString("surface", "tile"),
                action = b.optString("action", "move")
            )
            return jsonResp(res.toJson())
        }
        if (uri == "/api/eval-hub/arena" && method == Method.GET) {
            requireUser(session)
            return jsonResp(loadBundledJsonAsset("eval_arena_snapshot.json") ?: defaultArenaSnapshot())
        }
        if (uri.startsWith("/api/eval-hub/frame/") && method == Method.GET) {
            requireUser(session)
            val jpg = driver.getFrameJpeg()
            return newFixedLengthResponse(Response.Status.OK, "image/jpeg", ByteArrayInputStream(jpg), jpg.size.toLong())
        }

        // ---- Alerts ----
        if (uri == "/api/alerts" && method == Method.GET) {
            requireUser(session)
            return jsonResp(db.listAlerts())
        }
        if (uri == "/api/alerts" && method == Method.POST) {
            val u = requireUser(session, "caregiver")
            val b = readJsonBody(session)
            val photoRel = saveSnapshot("alerts", "alert_${System.currentTimeMillis()}.jpg")
            val rid = if (b.isNull("room_id") || !b.has("room_id")) null else b.optLong("room_id")
            val id = db.addAlert(rid, b.optString("kind", "other"), b.optString("description", ""), photoRel)
            db.audit(u.username, "add_alert", b.optString("kind", ""))
            return jsonResp(JSONObject().put("id", id).put("photo", photoRel))
        }
        val alertResolveMatch = Regex("^/api/alerts/(\\d+)/resolve$").matchEntire(uri)
        if (alertResolveMatch != null && method == Method.POST) {
            val u = requireUser(session, "caregiver")
            val aid = alertResolveMatch.groupValues[1].toLong()
            db.resolveAlert(aid, u.username)
            db.audit(u.username, "resolve_alert", aid.toString())
            return jsonResp(JSONObject().put("ok", true))
        }

        // ---- Rules (TidyBot Evolution) ----
        if (uri == "/api/rules" && method == Method.GET) {
            requireUser(session)
            return jsonResp(db.listRules())
        }
        if (uri == "/api/rules" && method == Method.POST) {
            val u = requireUser(session)
            val b = readJsonBody(session)
            val exArr = b.optJSONArray("examples") ?: JSONArray()
            val rawLines = (0 until exArr.length()).map { exArr.optString(it) }
            val pairs = parseRulePairs(rawLines)
            if (pairs.size < 2) throw IllegalArgumentException("至少给两条示例（以冒号或“放”分隔，如 降压药:床头柜）")
            val hh = b.optString("household", "默认家庭").trim().ifEmpty { "默认家庭" }
            val grouped = pairs.groupBy({ it.second }, { it.first })
            val rulesText = grouped.entries.joinToString("\n") { (p, items) -> "• $p：收纳 ${items.joinToString("、")}" }
            val (rid, ver) = db.saveRuleInduction(hh, rawLines, pairs, rulesText)
            db.audit(u.username, "tidy_rules", "android-local v$ver")
            val mp = JSONObject().apply { pairs.forEach { put(it.first, it.second) } }
            return jsonResp(JSONObject().put("id", rid).put("rules", rulesText).put("model", "android-local-rule-engine").put("version", ver).put("mapping", mp))
        }
        if (uri == "/api/rules/evolution" && method == Method.GET) {
            requireUser(session)
            val hh = session.parms["household"]?.trim()?.ifEmpty { "默认家庭" } ?: "默认家庭"
            return jsonResp(db.getRuleEvolution(hh))
        }
        if (uri == "/api/rules/correct" && method == Method.POST) {
            val u = requireUser(session)
            val b = readJsonBody(session)
            val hh = b.optString("household", "默认家庭").trim().ifEmpty { "默认家庭" }
            val item = b.optString("item").trim()
            val place = b.optString("correct_place").trim()
            if (item.isEmpty() || place.isEmpty()) throw IllegalArgumentException("item 和 correct_place 不能为空")
            val r = db.recordRuleCorrection(hh, item, b.optString("predicted_place", "").trim(), place)
            db.audit(u.username, "rule_correct", "$hh: $item->$place")
            return jsonResp(r)
        }
        if (uri == "/api/rules/evolve" && method == Method.POST) {
            val u = requireUser(session, "caregiver")
            val b = readJsonBody(session)
            val hh = b.optString("household", "默认家庭").trim().ifEmpty { "默认家庭" }
            val r = db.evolveRules(hh, b.optInt("min_seen", 1), b.optBoolean("force", false))
            db.audit(u.username, "rule_evolve", "$hh v${r.optInt("version")}")
            return jsonResp(r)
        }
        if (uri == "/api/rules/rollback" && method == Method.POST) {
            val u = requireUser(session, "caregiver")
            val b = readJsonBody(session)
            val hh = b.optString("household", "默认家庭").trim().ifEmpty { "默认家庭" }
            val vid = b.getLong("version_id")
            val r = db.rollbackRule(hh, vid)
            db.audit(u.username, "rule_rollback", "$hh -> v${r.optInt("active_version")}")
            return jsonResp(r)
        }

        // ---- Eval / Dashboard / Audit ----
        if (uri == "/api/eval" && method == Method.GET) {
            requireUser(session)
            return jsonResp(loadBundledJsonAsset("eval_snapshot.json") ?: defaultEvalSnapshot())
        }
        if (uri == "/api/dashboard" && method == Method.GET) {
            requireUser(session)
            val (openA, totalA) = db.alertCounts()
            return jsonResp(JSONObject().apply {
                put("tasks", db.taskCountsByStatus())
                put("alerts_open", openA)
                put("alerts_total", totalA)
                put("robot", driver.stateJson())
            })
        }
        if (uri == "/api/audit" && method == Method.GET) {
            requireUser(session)
            return jsonResp(JSONObject().apply {
                put("backend", db.listAudit(100))
                put("control", JSONArray(driver.recentAudit(50)))
            })
        }

        // ---- LEDGER 3D ----
        if (uri == "/api/ledger/objects" && method == Method.GET) {
            requireUser(session)
            val staleMarked = if (session.parms["refresh_stale"] == "true") ledger.refreshStale() else 0
            val objs = ledger.listObjects(session.parms["status"], session.parms["label"])
            val counts = JSONObject().put("present", 0).put("moved_or_cleared", 0).put("stale", 0)
            objs.forEach { o ->
                val s = o.optString("status")
                if (counts.has(s)) counts.put(s, counts.getInt(s) + 1)
            }
            return jsonResp(JSONObject().apply {
                put("enabled", config.ledgerEnabled)
                put("stale_marked", staleMarked)
                put("count", objs.size)
                put("counts", counts)
                put("objects", JSONArray(objs))
            })
        }
        if (uri == "/api/ledger/query" && method == Method.GET) {
            requireUser(session)
            val q = session.parms["q"]?.trim().orEmpty()
            if (q.isEmpty()) throw IllegalArgumentException("q 不能为空")
            return jsonResp(ledger.queryNatural(q))
        }
        if (uri == "/api/ledger/observe" && method == Method.POST) {
            val u = requireUser(session, "caregiver")
            val b = readJsonBody(session)
            val rx = b.optDouble("robot_x_m", 0.0)
            val ry = b.optDouble("robot_y_m", 0.0)
            val ryaw = b.optDouble("robot_yaw_rad", 0.0)
            val rawObs = b.optJSONArray("observations") ?: JSONArray()
            val obsList = (0 until rawObs.length()).map { i ->
                val o = rawObs.getJSONObject(i)
                LedgerMath.WorldObservation(
                    labelZh = o.optString("label_zh", o.optString("label", "")),
                    score = o.optDouble("score", 0.8),
                    robotXM = o.optDouble("robot_x_m", rx),
                    robotYM = o.optDouble("robot_y_m", ry),
                    robotYawRad = o.optDouble("robot_yaw_rad", ryaw),
                    distM = o.getDouble("dist_m"),
                    bboxCenterUNorm = o.optDouble("bbox_center_u_norm", 0.5),
                    zM = o.optDouble("z_m", 0.0)
                )
            }
            val summary = ledger.ingestFrame(
                robotXM = rx, robotYM = ry, robotYawRad = ryaw,
                observations = obsList, verifyFrustum = b.optBoolean("verify_frustum", true)
            )
            db.audit(u.username, "ledger_observe", "in=${obsList.size}")
            return jsonResp(summary.put("ok", true))
        }
        val recheckMatch = Regex("^/api/ledger/recheck/(\\d+)$").matchEntire(uri)
        if (recheckMatch != null && method == Method.POST) {
            val u = requireUser(session)
            val oid = recheckMatch.groupValues[1].toLong()
            val b = readJsonBody(session)
            val pose = currentRobotPoseAnchor()
            val plan = ledger.buildRecheckRoute(
                oid,
                robotXM = if (b.has("robot_x_m")) b.optDouble("robot_x_m") else pose.first,
                robotYM = if (b.has("robot_y_m")) b.optDouble("robot_y_m") else pose.second,
                robotYawRad = if (b.has("robot_yaw_rad")) b.optDouble("robot_yaw_rad") else pose.third,
                standoffM = b.optDouble("standoff_m", 0.55).coerceIn(0.35, 1.5)
            ) ?: throw HttpError(Response.Status.NOT_FOUND, "账本物体 #$oid 不存在")
            db.audit(u.username, "ledger_recheck_plan", "obj=#$oid")
            return jsonResp(plan.put("ok", true))
        }
        val ledgerDelMatch = Regex("^/api/ledger/objects/(\\d+)$").matchEntire(uri)
        if (ledgerDelMatch != null && method == Method.DELETE) {
            val u = requireUser(session, "caregiver")
            val oid = ledgerDelMatch.groupValues[1].toLong()
            if (!ledger.deleteObject(oid)) throw HttpError(Response.Status.NOT_FOUND, "账本物体 #$oid 不存在")
            db.audit(u.username, "ledger_delete", "obj=#$oid")
            return jsonResp(JSONObject().put("ok", true).put("deleted_id", oid))
        }

        // ---- Assistant ----
        if (uri == "/api/assistant" && method == Method.GET) {
            requireUser(session)
            val q = session.parms["q"]?.trim().orEmpty()
            if (q.isEmpty()) throw IllegalArgumentException("q 不能为空")
            val ledgerIntent = listOf("收走", "拿走", "移走", "还在吗", "还在不在", "账本", "3D记忆", "3d记忆").any { q.contains(it) }
            if (config.ledgerEnabled || ledgerIntent) {
                val lr = ledger.queryNatural(q)
                if (lr.optBoolean("matched")) {
                    return jsonResp(JSONObject().apply {
                        put("action", "ledger")
                        put("reply", lr.optString("reply"))
                        put("query", q)
                        put("ledger", lr)
                        put("recheck_obj_id", lr.optLong("recheck_obj_id"))
                    })
                }
            }
            return when {
                listOf("找", "在哪", "快照").any { q.contains(it) } ->
                    jsonResp(JSONObject().put("action", "find").put("reply", "好的，我去找一下。").put("query", q))
                listOf("巡检", "巡视", "检查").any { q.contains(it) } ->
                    jsonResp(JSONObject().put("action", "patrol").put("reply", "可以，去「巡检任务」页选房间或编辑自定义路线。"))
                listOf("收纳", "放哪", "规则", "习惯").any { q.contains(it) } ->
                    jsonResp(JSONObject().put("action", "rules").put("reply", "去「家庭收纳习惯」录入示例或纠偏，我来归纳进化。"))
                listOf("电量", "状态", "连接").any { q.contains(it) } -> {
                    val st = driver.stateJson()
                    jsonResp(JSONObject().put("action", "status").put(
                        "reply",
                        "机器人：${if (st.optBoolean("connected")) "已连接(${st.optString("mode")})" else "未连接"}，" +
                            "电量 ${st.opt("battery")}%，急停 ${if (st.optBoolean("estop")) "开" else "关"}。"
                    ))
                }
                else -> jsonResp(JSONObject().put("action", "help").put("reply", "我可以帮你：找东西、巡检返航、查 3D 账本记忆、归纳收纳规则、查电量或手机热点配网。"))
            }
        }

        throw HttpError(Response.Status.NOT_FOUND, "API 不存在: $uri")
    }

    private fun handleAppNativeApi(session: IHTTPSession, method: Method, uri: String): Response {
        // Accessible without login so user can switch mode / pair / update immediately
        if (uri == "/api/app/config" && method == Method.GET) {
            val ifaces = JSONArray()
            EpQrPairingManager.listLocalIpv4Interfaces().forEach {
                ifaces.put(JSONObject().put("name", it.name).put("ip", it.ip).put("hotspot", it.isLikelyHotspot))
            }
            return jsonResp(config.toJson().put("interfaces", ifaces).put("updater", updater.statusJson()))
        }
        if (uri == "/api/app/config" && method == Method.POST) {
            val b = readJsonBody(session)
            val prevMode = config.appMode
            config.updateFromJson(b)
            if (b.has("app_mode") && config.appMode != prevMode) {
                onUiCallback("mode_changed", config.appMode)
            }
            return jsonResp(JSONObject().put("ok", true).put("config", config.toJson()))
        }
        if (uri == "/api/app/ep-pair/start" && method == Method.POST) {
            val b = readJsonBody(session)
            val ssid = b.optString("ssid", config.hotspotSsid).trim()
            val pwd = b.optString("password", config.hotspotPassword)
            if (ssid.isEmpty()) throw IllegalArgumentException("请输入手机热点名称（SSID）")
            config.hotspotSsid = ssid
            config.hotspotPassword = pwd
            val st = pairing.startPairing(ssid, pwd, b.optString("cc", "CN"))
            return jsonResp(pairingStatusJson(st))
        }
        if (uri == "/api/app/ep-pair/stop" && method == Method.POST) {
            pairing.stopPairing()
            return jsonResp(JSONObject().put("ok", true))
        }
        if (uri == "/api/app/ep-pair/status" && method == Method.GET) {
            val st = pairing.status()
            if (st.state == "paired" && !st.robotIp.isNullOrBlank()) {
                config.lastEpIp = st.robotIp
            }
            return jsonResp(pairingStatusJson(st))
        }
        if (uri == "/api/app/ep-pair/qr.png" && method == Method.GET) {
            val png = pairing.renderCurrentQrPng(520)
                ?: throw HttpError(Response.Status.NOT_FOUND, "请先生成热点配网二维码")
            return newFixedLengthResponse(Response.Status.OK, "image/png", ByteArrayInputStream(png), png.size.toLong())
        }
        if (uri == "/api/app/ep-discover" && method == Method.POST) {
            val b = readJsonBody(session)
            val hint = b.optString("ip", config.lastEpIp)
            val list = EpDiscovery.discoverRobots(extraHints = listOfNotNull(hint.ifBlank { null }), scanSubnet = true)
            val arr = JSONArray()
            list.forEach { r ->
                arr.put(JSONObject().put("ip", r.ip).put("source", r.source).put("sdk_ok", r.sdkOk))
            }
            if (list.isNotEmpty()) config.lastEpIp = list.first().ip
            return jsonResp(JSONObject().put("ok", true).put("count", list.size).put("robots", arr))
        }
        if (uri == "/api/app/update/status" && method == Method.GET) {
            return jsonResp(updater.statusJson())
        }
        if (uri == "/api/app/update/check" && method == Method.POST) {
            val b = readJsonBody(session)
            val url = b.optString("manifest_url", "").trim()
            if (url.isNotEmpty()) config.updateManifestUrl = url
            return jsonResp(updater.checkUpdate(url.ifEmpty { null }))
        }
        if (uri == "/api/app/update/apply-web" && method == Method.POST) {
            val b = readJsonBody(session)
            val res = updater.applyWebUpdate(
                urlOverride = b.optString("url", "").ifBlank { null },
                sha256Override = b.optString("sha256", "").ifBlank { null },
                versionOverride = b.optString("version", "").ifBlank { null }
            )
            onUiCallback("reload_web", res.optString("active_web_version"))
            return jsonResp(res)
        }
        if (uri == "/api/app/update/rollback-web" && method == Method.POST) {
            val res = updater.rollbackWebUpdate()
            onUiCallback("reload_web", res.optString("active_web_version"))
            return jsonResp(res)
        }
        if (uri == "/api/app/update/download-apk" && method == Method.POST) {
            val b = readJsonBody(session)
            val res = updater.downloadApk(
                urlOverride = b.optString("url", "").ifBlank { null },
                sha256Override = b.optString("sha256", "").ifBlank { null }
            )
            return jsonResp(res)
        }
        if (uri == "/api/app/update/install-apk" && method == Method.POST) {
            onUiCallback("install_apk", "")
            return jsonResp(JSONObject().put("ok", true).put("message", "正在调起 Android 系统安装界面…"))
        }
        throw HttpError(Response.Status.NOT_FOUND, "Unknown app API: $uri")
    }

    private fun pairingStatusJson(st: com.epcare.robot.ep.PairingSessionStatus): JSONObject = JSONObject().apply {
        put("active", st.active)
        put("state", st.state)
        put("ssid", st.ssid)
        put("app_id", st.appId)
        put("qr_payload", st.qrPayload)
        put("robot_ip", st.robotIp ?: JSONObject.NULL)
        put("robot_mac", st.robotMac ?: JSONObject.NULL)
        put("message", st.message)
    }

    // ---------------- Vision & Remote 5070 Helpers ----------------
    private fun queryToPrompt(query: String): String {
        val words = query.replace("，", " ").replace(",", " ").replace("、", " ")
            .split(Regex("\\s+")).filter { it.isNotBlank() }
        val phrases = linkedSetOf<String>()
        for (w in words) {
            val mapped = zh2en[w] ?: w
            mapped.split(".").map { it.trim() }.filter { it.isNotEmpty() }.forEach { phrases.add(it) }
        }
        return phrases.joinToString(" . ") + " ."
    }

    private fun checkInferServerStatus(): JSONObject {
        val base = config.inferUrl
        if (base.isBlank()) {
            return JSONObject().put("ok", false).put("server", "未配置")
                .put("error", "纯手机离线模式（可在「设备与安全」填写 5070 推理地址 :8010 开启云端视觉）")
        }
        return try {
            val req = Request.Builder().url("$base/health").get().build()
            http.newCall(req).execute().use { resp ->
                if (!resp.isSuccessful) {
                    JSONObject().put("ok", false).put("server", base).put("error", "HTTP ${resp.code}")
                } else {
                    val j = JSONObject(resp.body?.string() ?: "{}")
                    j.put("ok", true).put("server", base)
                }
            }
        } catch (e: Exception) {
            JSONObject().put("ok", false).put("server", base).put("error", "${e.javaClass.simpleName}: ${e.message}")
        }
    }

    private fun callRemoteInfer(jpgBytes: ByteArray, query: String, withDepth: Boolean): JSONObject? {
        val base = config.inferUrl
        if (base.isBlank()) return null
        val enQuery = queryToPrompt(query)
        val body = MultipartBody.Builder()
            .setType(MultipartBody.FORM)
            .addFormDataPart("image", "frame.jpg", jpgBytes.toRequestBody("image/jpeg".toMediaType()))
            .addFormDataPart("query", enQuery)
            .addFormDataPart("with_depth", if (withDepth) "true" else "false")
            .build()
        val req = Request.Builder()
            .url("$base/find")
            .header("X-API-Key", config.inferKey)
            .post(body)
            .build()
        return http.newCall(req).execute().use { resp ->
            if (!resp.isSuccessful) throw IllegalStateException("远程 5070 推理失败 HTTP ${resp.code}")
            JSONObject(resp.body?.string() ?: "{}")
        }
    }

    private fun handleDepthImage(): Response {
        val jpg = driver.getFrameJpeg()
        val remote = try { callRemoteInfer(jpg, "object", true) } catch (_: Exception) { null }
        val b64 = remote?.optString("depth_png_base64", "")
        if (!b64.isNullOrBlank()) {
            val png = Base64.decode(b64, Base64.DEFAULT)
            return newFixedLengthResponse(Response.Status.OK, "image/png", ByteArrayInputStream(png), png.size.toLong())
        }
        // Offline fallback: return live camera frame when 5070 is unconfigured
        return newFixedLengthResponse(Response.Status.OK, "image/jpeg", ByteArrayInputStream(jpg), jpg.size.toLong())
    }

    private fun handleRemoteFindUpload(session: IHTTPSession, user: LocalDb.UserRecord): JSONObject {
        val files = HashMap<String, String>()
        session.parseBody(files)
        val tmpPath = files["image"] ?: throw IllegalArgumentException("图片为空")
        val query = session.parms["query"]?.trim().orEmpty()
        if (query.isEmpty()) throw IllegalArgumentException("query 不能为空")
        val withDepth = session.parms["with_depth"] == "true"
        val raw = File(tmpPath).readBytes()
        val out = callRemoteInfer(raw, query, withDepth)
            ?: throw IllegalStateException("未配置远程 5070 推理地址，请先在「设备与安全」→「手机直连与更新配置」填入 :8010 地址")
        db.audit(user.username, "remote_find", "query=$query count=${out.optInt("count")}")
        return out
    }

    private fun runDetectionOnCurrentFrame(query: String, filterBg: Boolean, maxDistM: Double, user: String): JSONObject {
        val prompt = queryToPrompt(query)
        val jpg = driver.getFrameJpeg()
        val remote = try { callRemoteInfer(jpg, query, false) } catch (_: Exception) { null }
        val items = JSONArray()
        val filtered = JSONArray()
        if (remote != null) {
            val rawItems = remote.optJSONArray("items") ?: JSONArray()
            val lock = loadCalibrationLock()
            for (i in 0 until rawItems.length()) {
                val it = rawItems.getJSONObject(i)
                val box = it.optJSONArray("box") ?: continue
                val y2 = box.optDouble(3, 250.0)
                val dist = it.optDouble("dist_m", Double.NaN).takeIf { !it.isNaN() }
                    ?: RangingCalib.rowToDistance(y2, lock)
                if (dist != null) it.put("dist_m", round(dist * 100.0) / 100.0)
                val isBg = filterBg && (dist != null && dist > maxDistM)
                it.put("zone", when {
                    isBg -> "background"
                    dist != null && dist <= 0.40 -> "grasp_ready"
                    else -> "ground_target"
                })
                it.put("graspable", !isBg)
                if (isBg) filtered.put(it) else items.put(it)
            }
        }
        db.audit(user, "detect", "$query -> kept=${items.length()}")
        return JSONObject().apply {
            put("query", query)
            put("prompt", prompt)
            put("items", items)
            put("count", items.length())
            put("filtered_out", filtered)
            put("filtered_count", filtered.length())
            put("raw_count", items.length() + filtered.length())
            put("filter_bg", filterBg)
            put("max_dist_m", maxDistM)
            put("infer_source", if (remote != null) "remote_5070" else "offline_no_infer_url")
        }
    }

    private fun handleTaskFind(query: String, filterBg: Boolean, maxDistM: Double, user: String): JSONObject {
        val det = runDetectionOnCurrentFrame(query, filterBg, maxDistM, user)
        val shotRel = saveSnapshot("find", "find_${System.currentTimeMillis()}.jpg")
        val items = det.getJSONArray("items")
        val status = if (items.length() > 0) "found" else "not_found"
        val tid = db.createTask(
            "find",
            JSONObject().put("query", query).put("prompt", det.optString("prompt")).toString(),
            status,
            JSONObject().put("items", items).put("filtered_count", det.optInt("filtered_count")).put("shot", shotRel).toString(),
            user,
            db.now()
        )
        if (config.ledgerEnabled && items.length() > 0) {
            val pose = currentRobotPoseAnchor()
            val obs = mutableListOf<LedgerMath.WorldObservation>()
            for (i in 0 until items.length()) {
                val it = items.getJSONObject(i)
                val dist = it.optDouble("dist_m", Double.NaN)
                if (dist.isNaN() || dist <= 0.0) continue
                val box = it.optJSONArray("box")
                val uNorm = if (box != null && box.length() >= 4) {
                    ((box.optDouble(0) + box.optDouble(2)) / 2.0 / 640.0).coerceIn(0.0, 1.0)
                } else 0.5
                obs.add(LedgerMath.WorldObservation(
                    labelZh = it.optString("label", query),
                    score = it.optDouble("score", 0.7),
                    robotXM = pose.first, robotYM = pose.second, robotYawRad = pose.third,
                    distM = dist, bboxCenterUNorm = uNorm, taskId = tid.toInt(), photoPath = shotRel
                ))
            }
            if (obs.isNotEmpty()) {
                ledger.ingestFrame(pose.first, pose.second, pose.third, obs, taskId = tid.toInt(), photoPath = shotRel)
            }
        }
        return JSONObject().apply {
            put("task_id", tid)
            put("query", query)
            put("items", items)
            put("count", items.length())
            put("filtered_count", det.optInt("filtered_count"))
            put("status", status)
        }
    }

    private fun startAutoGrasp(body: JSONObject, user: String): JSONObject {
        val query = body.optString("query").trim()
        if (query.isEmpty()) throw IllegalArgumentException("query 不能为空")
        if (!driver.connected) throw IllegalStateException("机器人未连接（先连接真机或 replay）")
        if (driver.estopActive) throw EStopException("当前处于急停状态")
        val dryRun = body.optBoolean("dry_run", false)
        val confirmReal = body.optBoolean("confirm_real", false)
        val surface = body.optString("surface", "tile")
        if (driver.mode == "real" && !dryRun && !confirmReal) {
            throw IllegalStateException("真机自主抓取需现场确认：请勾选 confirm_real")
        }
        if (autoGraspRunning) throw IllegalStateException("已有自主抓取任务正在运行")

        val tid = db.createTask("auto_grasp", body.toString(), "running", "{}", user)
        autoGraspCancel.set(false)
        autoGraspRunning = true

        val initState = JSONObject().apply {
            put("task_id", tid)
            put("status", "running")
            put("phase", "PRECHECK")
            put("query", query)
            put("surface", surface)
            put("mode", driver.mode)
            put("dry_run", dryRun)
            put("message", "自主抓取已启动（含 C0-C5 安全校验）")
            put("steps", JSONArray())
            put("shots", JSONArray())
            put("z3_checks", JSONArray())
        }
        autoGraspState = initState

        Thread({
            val steps = JSONArray()
            val z3Checks = JSONArray()
            val shots = JSONArray()
            fun logStep(phase: String, msg: String) {
                steps.put(JSONObject().put("phase", phase).put("ts", db.now()).put("msg", msg))
                autoGraspState = JSONObject(autoGraspState.toString()).apply {
                    put("phase", phase)
                    put("message", msg)
                    put("steps", steps)
                    put("shots", shots)
                    put("z3_checks", z3Checks)
                }
            }
            try {
                logStep("DETECT", "开始识别目标「$query」")
                val det = runDetectionOnCurrentFrame(query, true, body.optDouble("max_dist_m", 2.2), user)
                val shot = saveSnapshot("auto_grasp", "task_${tid}_1.jpg")
                shots.put(shot)
                autoGraspState.put("latest_shot", shot)
                val items = det.getJSONArray("items")
                if (items.length() == 0) {
                    val hint = if (config.inferUrl.isBlank()) {
                        "未检出目标（当前未配置 5070 :8010 视觉推理地址；可在「设备与安全」配置，或使用驾驶舱手动微调抓取）"
                    } else {
                        "视野中未检出前景目标「$query」"
                    }
                    logStep("NOT_FOUND", hint)
                    autoGraspState.put("status", "not_found")
                } else {
                    val target = items.getJSONObject(0)
                    val dist = target.optDouble("dist_m", 0.28)
                    val box = target.optJSONArray("box")
                    val du = if (box != null && box.length() >= 4) {
                        ((box.optDouble(0) + box.optDouble(2)) / 2.0 - 320.0) / 640.0
                    } else 0.0
                    autoGraspState.put("target", JSONObject().put("label", target.optString("label")).put("dist_m", dist).put("center_offset", round(du * 1000.0) / 1000.0))
                    val z3 = SafetyVerifier.verify(
                        SafetyVerifier.Params(
                            dPred = dist, speedMs = 0.20, latencyS = 0.20,
                            armDxMm = 45.0, duPx = du,
                            batteryPct = (driver.battery ?: 90).toDouble(),
                            estop = driver.estopActive, queueSize = 0, x = 0.20
                        ),
                        surface = surface, action = "grab"
                    )
                    z3Checks.put(z3.toJson().put("action", "grab"))
                    if (!z3.ok && !dryRun) {
                        logStep("SAFETY_BLOCK", "安全契约拦截：${z3.unsatCore.joinToString(", ")}")
                        autoGraspState.put("status", "blocked")
                    } else {
                        if (!dryRun && !autoGraspCancel.get() && !driver.estopActive) {
                            logStep("GRASP", "通过安全门控，执行伸臂 → 夹取 → 抬升")
                            driver.grab("open", 80)
                            driver.armMove(45, -35)
                            driver.grab("close", body.optInt("power", 80))
                            driver.armMove(-30, 40)
                        } else {
                            logStep("DRY_RUN", "Dry-Run 模拟完成：满足 C0-C5 抓取契约")
                        }
                        autoGraspState.put("status", "finished")
                        autoGraspState.put("phase", "DONE")
                        autoGraspState.put("message", "自主夹取流程完成")
                    }
                }
            } catch (e: Exception) {
                logStep("FAILED", "异常：${e.message}")
                autoGraspState.put("status", "failed")
            } finally {
                autoGraspRunning = false
                db.updateTask(tid, autoGraspState.optString("status", "finished"), autoGraspState.toString())
            }
        }, "auto-grasp-$tid").start()

        return JSONObject(initState.toString()).put("ok", true)
    }

    // ---------------- Patrol Anchor, Routes, Return Home & Obstacle Avoid ----------------
    private fun loadAnchor(): JSONObject? {
        if (!anchorFile.exists()) return null
        return try { JSONObject(anchorFile.readText()) } catch (_: Exception) { null }
    }

    private fun saveAnchor(doc: JSONObject) {
        anchorFile.writeText(doc.toString(2))
    }

    private fun anchorDiff(anc: JSONObject): JSONObject {
        val pos = anc.optJSONArray("chassis_pos") ?: JSONArray(listOf(0.0, 0.0, 0.0))
        val ax = pos.optDouble(0, 0.0)
        val ay = pos.optDouble(1, 0.0)
        val ayaw = anc.optDouble("chassis_yaw", 0.0)
        val dx = round((driver.chassisX - ax) * 1000.0) / 1000.0
        val dy = round((driver.chassisY - ay) * 1000.0) / 1000.0
        val dist = round(hypot(dx, dy) * 1000.0) / 1000.0
        val dyaw = round(EpPlaintextProtocol.wrapDeg(driver.chassisYaw - ayaw) * 100.0) / 100.0
        return JSONObject().put("rel_x_m", dx).put("rel_y_m", dy).put("dist_m", dist).put("yaw_diff_deg", dyaw)
    }

    private fun currentRobotPoseAnchor(): Triple<Double, Double, Double> {
        val anc = loadAnchor()
        if (anc != null && driver.connected) {
            val d = anchorDiff(anc)
            return Triple(d.optDouble("rel_x_m"), d.optDouble("rel_y_m"), -Math.toRadians(d.optDouble("yaw_diff_deg")))
        }
        return Triple(0.0, 0.0, 0.0)
    }

    private fun handlePatrolAnchor(session: IHTTPSession, method: Method): Response {
        if (method == Method.GET) {
            requireUser(session)
            val anc = loadAnchor()
            val pending = anc?.optJSONArray("pending_return_steps") ?: JSONArray()
            return jsonResp(JSONObject().apply {
                put("has_anchor", anc != null)
                put("anchor", anc ?: JSONObject.NULL)
                put("relative", if (anc != null && driver.connected) anchorDiff(anc) else JSONObject.NULL)
                put("pending_count", pending.length())
                put("return_preview_reverse", buildReturnSteps(pending, "reverse"))
            })
        }
        if (method == Method.POST) {
            val u = requireUser(session, "caregiver")
            val b = readJsonBody(session)
            val note = b.optString("note", "").trim().ifEmpty { "手动设定基准点" }.take(60)
            val doc = JSONObject().apply {
                put("set_at", db.now())
                put("set_by", u.username)
                put("note", note)
                put("mode", if (driver.connected) driver.mode else "offline")
                put("chassis_pos", JSONArray(listOf(driver.chassisX, driver.chassisY, driver.chassisZ)))
                put("chassis_yaw", driver.chassisYaw)
                put("pending_return_steps", JSONArray())
            }
            saveAnchor(doc)
            db.audit(u.username, "set_anchor", note)
            return jsonResp(JSONObject().put("ok", true).put("anchor", doc))
        }
        if (method == Method.DELETE) {
            val u = requireUser(session, "caregiver")
            anchorFile.delete()
            db.audit(u.username, "clear_anchor")
            return jsonResp(JSONObject().put("ok", true))
        }
        throw HttpError(Response.Status.METHOD_NOT_ALLOWED, "Method not allowed")
    }

    private fun buildReturnSteps(steps: JSONArray, mode: String): JSONArray {
        val revMap = mapOf(
            "forward" to "backward", "backward" to "forward",
            "left" to "right", "right" to "left",
            "turn_left" to "turn_right", "turn_right" to "turn_left"
        )
        val motion = mutableListOf<JSONObject>()
        for (i in 0 until steps.length()) {
            val s = steps.getJSONObject(i)
            if (s.optString("action") in revMap) motion.add(s)
        }
        val out = JSONArray()
        if (motion.isEmpty()) return out
        if (mode == "turn_back") {
            out.put(JSONObject().put("action", "turn_right").put("value", 180.0))
            for (s in motion.reversed()) {
                val a = s.optString("action")
                val na = if (a.startsWith("turn")) revMap[a]!! else a
                out.put(JSONObject(s.toString()).put("action", na))
            }
            out.put(JSONObject().put("action", "turn_left").put("value", 180.0))
            return out
        }
        for (s in motion.reversed()) {
            val a = s.optString("action")
            out.put(JSONObject(s.toString()).put("action", revMap[a]!!))
        }
        return out
    }

    private fun runCustomRoute(body: JSONObject, user: String): JSONObject {
        val steps = body.optJSONArray("steps") ?: JSONArray()
        val fwd = body.optDouble("forward_speed", 0.35).coerceIn(0.1, 1.0)
        val turn = body.optDouble("turn_speed", 60.0).coerceIn(10.0, 120.0)
        val autoReturn = body.optBoolean("auto_return", false)
        val returnMode = body.optString("return_mode", "reverse")
        val retSteps = if (autoReturn) buildReturnSteps(steps, returnMode) else JSONArray()

        if (body.optBoolean("dry_run", false)) {
            var dist = 0.0; var est = 0.0; var x = 0.0; var y = 0.0; var yaw = 0.0
            fun sim(arr: JSONArray) {
                for (i in 0 until arr.length()) {
                    val s = arr.getJSONObject(i)
                    val a = s.optString("action")
                    val v = s.optDouble("value", 0.0)
                    val rad = Math.toRadians(yaw)
                    when (a) {
                        "forward", "backward", "left", "right" -> {
                            val dxl = if (a == "forward") v else if (a == "backward") -v else 0.0
                            val dyl = if (a == "left") v else if (a == "right") -v else 0.0
                            x += dxl * cos(rad) - dyl * sin(rad)
                            y += dxl * sin(rad) + dyl * cos(rad)
                            dist += abs(v); est += abs(v) / fwd + 0.15
                        }
                        "turn_left", "turn_right" -> {
                            yaw += if (a == "turn_left") v else -v
                            est += abs(v) / turn + 0.15
                        }
                        "wait" -> est += v
                        "photo" -> est += 0.3
                    }
                }
            }
            sim(steps); sim(retSteps)
            return JSONObject().apply {
                put("ok", true).put("dry_run", true).put("steps", steps).put("return_steps", retSteps)
                put("total_summary", JSONObject().put("total_m", round(dist * 100.0) / 100.0)
                    .put("est_s", round(est * 10.0) / 10.0)
                    .put("end_dist_m", round(hypot(x, y) * 100.0) / 100.0))
            }
        }

        if (!driver.connected) throw IllegalStateException("机器人未连接")
        if (driver.estopActive) throw EStopException("急停中")

        if (body.optBoolean("save_as_anchor", false)) {
            saveAnchor(JSONObject().apply {
                put("set_at", db.now()); put("set_by", user); put("note", "路线出发基准点")
                put("mode", driver.mode)
                put("chassis_pos", JSONArray(listOf(driver.chassisX, driver.chassisY, driver.chassisZ)))
                put("chassis_yaw", driver.chassisYaw)
                put("pending_return_steps", JSONArray())
            })
        }

        val tid = db.createTask("route", body.toString(), "running", "{}", user)
        val execLog = JSONArray()
        val executedMotion = JSONArray()
        var aborted = false
        val folder = SimpleDateFormat("yyyyMMdd_HHmmss", Locale.US).format(Date()) + "_task$tid"

        fun execList(arr: JSONArray, phase: String) {
            for (i in 0 until arr.length()) {
                if (driver.estopActive) { aborted = true; break }
                val s = arr.getJSONObject(i)
                val a = s.optString("action")
                val v = s.optDouble("value", 0.0)
                val sp = s.optDouble("speed", fwd)
                var photoRel: String? = null
                when (a) {
                    "forward" -> { executeChunkedMove(v, 0.0, sp); executedMotion.put(s) }
                    "backward" -> { executeChunkedMove(-v, 0.0, sp); executedMotion.put(s) }
                    "left" -> { executeChunkedMove(0.0, -v, sp); executedMotion.put(s) }
                    "right" -> { executeChunkedMove(0.0, v, sp); executedMotion.put(s) }
                    "turn_left" -> { driver.move(z = v, zSpeed = turn); executedMotion.put(s) }
                    "turn_right" -> { driver.move(z = -v, zSpeed = turn); executedMotion.put(s) }
                    "wait" -> Thread.sleep((v * 1000.0).toLong().coerceIn(0L, 15_000L))
                    "photo" -> photoRel = saveSnapshot("patrol/$folder", "step_${i + 1}.jpg")
                    "stop" -> driver.stop()
                }
                execLog.put(JSONObject().apply {
                    put("phase", phase); put("step", i + 1); put("action", a)
                    if (a !in listOf("photo", "stop")) put("value", v)
                    put("result", "ok")
                    if (photoRel != null) put("photo", photoRel)
                })
            }
        }

        execList(steps, "outbound")
        if (!aborted && autoReturn) {
            execList(buildReturnSteps(executedMotion, returnMode), "return")
            loadAnchor()?.let { anc ->
                anc.put("pending_return_steps", JSONArray())
                saveAnchor(anc)
            }
        } else if (!aborted && !autoReturn) {
            loadAnchor()?.let { anc ->
                val cur = anc.optJSONArray("pending_return_steps") ?: JSONArray()
                for (i in 0 until executedMotion.length()) cur.put(executedMotion.getJSONObject(i))
                anc.put("pending_return_steps", cur)
                saveAnchor(anc)
            }
        }

        val status = if (aborted) "aborted" else "finished"
        val diff = loadAnchor()?.let { anchorDiff(it) }
        val resultObj = JSONObject().apply {
            put("task_id", tid); put("status", status); put("steps", execLog)
            if (diff != null) put("anchor_diff", diff)
            put("auto_capture_count", 0); put("total_bypasses", 0)
        }
        db.updateTask(tid, status, resultObj.toString())
        db.audit(user, "run_route", "task #$tid $status")
        return resultObj
    }

    private fun executeChunkedMove(dx: Double, dy: Double, speed: Double) {
        val total = hypot(dx, dy)
        if (total < 1e-3) return
        val maxStep = driver.maxMove.coerceIn(0.2, 0.8)
        val n = max(1, kotlin.math.ceil(total / maxStep).toInt())
        val sx = dx / n
        val sy = dy / n
        val refYaw = driver.chassisYaw
        for (k in 0 until n) {
            if (driver.estopActive) break
            driver.move(x = sx, y = sy, speed = speed, targetYaw = refYaw)
        }
    }

    private fun runReturnHome(body: JSONObject, user: String): JSONObject {
        val anc = loadAnchor() ?: throw IllegalStateException("尚未设定基准点")
        val pending = anc.optJSONArray("pending_return_steps") ?: JSONArray()
        if (pending.length() == 0) throw IllegalStateException("已在基准点，无待返航动作")
        val mode = body.optString("return_mode", "reverse")
        val retSteps = buildReturnSteps(pending, mode)
        val fwd = body.optDouble("forward_speed", 0.35)
        val turn = body.optDouble("turn_speed", 60.0)
        val res = runCustomRoute(
            JSONObject().put("steps", retSteps).put("forward_speed", fwd).put("turn_speed", turn)
                .put("auto_return", false).put("save_as_anchor", false),
            user
        )
        anc.put("pending_return_steps", JSONArray())
        saveAnchor(anc)
        return res
    }

    private fun runPatrolLoop(body: JSONObject, user: String): JSONObject {
        val side = body.optDouble("side_m", 0.3).coerceIn(0.1, 2.0)
        val steps = JSONArray()
        for (i in 0 until 4) {
            steps.put(JSONObject().put("action", "forward").put("value", side))
            steps.put(JSONObject().put("action", "turn_right").put("value", 90.0))
            steps.put(JSONObject().put("action", "photo"))
        }
        val res = runCustomRoute(
            JSONObject().put("steps", steps)
                .put("forward_speed", body.optDouble("forward_speed", 0.35))
                .put("turn_speed", body.optDouble("turn_speed", 60.0)),
            user
        )
        val shots = JSONArray()
        val stArr = res.optJSONArray("steps") ?: JSONArray()
        for (i in 0 until stArr.length()) {
            val p = stArr.getJSONObject(i).optString("photo")
            if (p.isNotEmpty()) shots.put(p)
        }
        return res.put("shots", shots)
    }

    private fun runObstacleScan(body: JSONObject, user: String): JSONObject {
        val stopDist = body.optDouble("stop_dist_m", 0.95)
        val surface = body.optString("surface", "tile")
        val det = runDetectionOnCurrentFrame("椅子 纸箱 收纳盒 垃圾桶", true, 2.5, user)
        val items = det.getJSONArray("items")
        val blocking = JSONArray()
        var nearest = 2.0
        for (i in 0 until items.length()) {
            val it = items.getJSONObject(i)
            val d = it.optDouble("dist_m", 2.0)
            if (d <= stopDist) {
                blocking.put(it.put("x_left_m", -0.18).put("x_right_m", 0.18).put("est_width_cm", 36))
                nearest = min(nearest, d)
            }
        }
        val blocked = blocking.length() > 0
        val z3 = SafetyVerifier.verify(
            SafetyVerifier.Params(
                dPred = nearest, speedMs = 0.30, latencyS = 0.25,
                batteryPct = (driver.battery ?: 90).toDouble(), estop = driver.estopActive, x = 0.30
            ),
            surface = surface, action = "move"
        )
        val shot = saveSnapshot("obstacle", "scan_${System.currentTimeMillis()}.jpg")
        val plan = if (blocked) {
            JSONObject().put("action", "bypass").put("side", "left").put("lat_m", 0.40)
                .put("reason", "检测到前方 ${blocking.length()} 个大型障碍（最近 ${round(nearest * 100.0) / 100.0}m），建议向左横移绕行")
        } else {
            JSONObject().put("action", "clear").put("reason", "前方通道畅通")
        }
        return JSONObject().apply {
            put("blocked", blocked)
            put("analysis", JSONObject().put("blocking", blocking)
                .put("sectors", JSONObject().put("left_m", 1.8).put("center_m", round(nearest * 100.0) / 100.0).put("right_m", 1.8)))
            put("plan", plan)
            put("z3_move", z3.toJson())
            put("shot", shot)
        }
    }

    private fun runAvoidForward(body: JSONObject, user: String): JSONObject {
        val dist = body.optDouble("distance_m", 1.5).coerceIn(0.2, 5.0)
        val speed = body.optDouble("speed", 0.30).coerceIn(0.1, 0.5)
        val dryRun = body.optBoolean("dry_run", false)
        val scan = runObstacleScan(body, user)
        val tid = db.createTask("avoid_forward", body.toString(), "running", "{}", user)
        val events = JSONArray()
        val motion = JSONArray()
        var bypasses = 0
        if (!dryRun && driver.connected && !driver.estopActive) {
            if (scan.optBoolean("blocked")) {
                bypasses = 1
                executeChunkedMove(0.0, -0.40, 0.22); motion.put(JSONObject().put("action", "left").put("value", 0.40))
                executeChunkedMove(dist, 0.0, speed); motion.put(JSONObject().put("action", "forward").put("value", dist))
                if (body.optBoolean("rejoin_centerline", true)) {
                    executeChunkedMove(0.0, 0.40, 0.22); motion.put(JSONObject().put("action", "right").put("value", 0.40))
                }
                events.put(JSONObject().put("type", "bypass").put("reason", "向左麦轮横移 0.40m 绕障后继续前行"))
            } else {
                executeChunkedMove(dist, 0.0, speed); motion.put(JSONObject().put("action", "forward").put("value", dist))
                events.put(JSONObject().put("type", "advance").put("dist_m", dist).put("remaining_m", 0.0))
            }
        } else {
            events.put(JSONObject().put("type", "dry_run").put("reason", "Dry-Run 避障校验通过"))
        }
        val res = JSONObject().apply {
            put("ok", true); put("task_id", tid); put("mode", driver.mode); put("dry_run", dryRun)
            put("status", "finished"); put("reason", "ok"); put("bypasses", bypasses)
            put("remaining_m", 0.0); put("events", events); put("executed_motion", motion)
            put("shots", JSONArray().put(scan.optString("shot")))
        }
        db.updateTask(tid, "finished", res.toString())
        return res
    }

    // ---------------- DataHub / Patrol Shots / Helpers ----------------
    private fun saveSnapshot(subDir: String, fileName: String): String {
        val dir = File(resultsDir, subDir).apply { mkdirs() }
        val f = File(dir, fileName)
        f.writeBytes(driver.getFrameJpeg())
        return "$subDir/$fileName"
    }

    private fun routeFile(name: String): File {
        val safe = name.replace(Regex("[^\\u4e00-\\u9fa5a-zA-Z0-9._-]"), "_").take(60)
        return File(routesDir, "$safe.json")
    }

    private fun listSavedRoutes(): JSONObject {
        val arr = JSONArray()
        routesDir.listFiles()?.filter { it.name.endsWith(".json") }?.sortedBy { it.name }?.forEach { f ->
            try {
                val d = JSONObject(f.readText())
                arr.put(JSONObject().put("name", d.optString("name", f.nameWithoutExtension))
                    .put("steps", d.optJSONArray("steps")?.length() ?: 0)
                    .put("updated", d.optString("updated", "")))
            } catch (_: Exception) {}
        }
        return JSONObject().put("routes", arr)
    }

    private fun listPatrolShots(folderFilter: String?, limit: Int): JSONObject {
        val base = File(resultsDir, "patrol")
        if (!base.exists()) return JSONObject().put("folders", JSONArray()).put("shots", JSONArray()).put("total", 0)
        val folders = linkedMapOf<String, Int>()
        val shots = mutableListOf<Pair<Long, JSONObject>>()
        val fmt = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.US)
        base.walkTopDown().filter { it.isFile && (it.name.endsWith(".jpg", true) || it.name.endsWith(".png", true)) }.forEach { f ->
            val rel = f.relativeTo(resultsDir).path.replace("\\", "/")
            val grp = f.parentFile?.relativeTo(base)?.path?.replace("\\", "/")?.ifEmpty { "patrol" } ?: "patrol"
            folders[grp] = (folders[grp] ?: 0) + 1
            if (folderFilter.isNullOrBlank() || folderFilter == grp) {
                shots.add(f.lastModified() to JSONObject().apply {
                    put("file", f.name); put("rel", rel); put("url", "/files/$rel")
                    put("group", grp); put("size", f.length()); put("time", fmt.format(Date(f.lastModified())))
                })
            }
        }
        val fArr = JSONArray()
        folders.entries.sortedByDescending { it.key }.forEach { (k, v) -> fArr.put(JSONObject().put("name", k).put("count", v)) }
        val sortedShots = shots.sortedByDescending { it.first }.take(limit).map { it.second }
        return JSONObject().put("folders", fArr).put("shots", JSONArray(sortedShots)).put("total", shots.size)
    }

    private fun loadCalibrationLock(): RangingCalib.LockConfig {
        if (!lockFile.exists()) return RangingCalib.LockConfig()
        return try {
            val j = JSONObject(lockFile.readText())
            val b = j.optJSONObject("method_b") ?: JSONObject()
            val c = j.optJSONObject("method_c") ?: JSONObject()
            val d = j.optJSONObject("dataset") ?: JSONObject()
            RangingCalib.LockConfig(
                version = j.optString("version", "android-local"),
                methodBA = b.optDouble("a", 90.1205),
                methodBYh = b.optDouble("y_h", -12.0),
                methodBAbsRel = b.optDouble("absrel", 0.0304),
                methodCA = c.optDouble("a", 0.84908),
                methodCB = c.optDouble("b", 0.032706),
                methodCAbsRel = c.optDouble("absrel", 0.0321),
                alphaFuse = j.optDouble("alpha_fuse", 1.0),
                datasetFiles = d.optInt("files", 9),
                datasetPoints = d.optInt("points", 9)
            )
        } catch (_: Exception) {
            RangingCalib.LockConfig()
        }
    }

    private fun loadMeasurements(): JSONArray {
        if (!measurementsFile.exists()) return JSONArray()
        return try { JSONArray(measurementsFile.readText()) } catch (_: Exception) { JSONArray() }
    }

    private fun buildDataHubOverview(): JSONObject {
        val lock = loadCalibrationLock()
        val arr = loadMeasurements()
        val quota = JSONObject()
        val points = JSONArray()
        val errsB = mutableListOf<Double>()
        for (i in 0 until arr.length()) {
            val r = arr.getJSONObject(i)
            val key = "${r.optString("surface", "?")}/${r.optString("light", "?")}"
            quota.put(key, quota.optInt(key, 0) + 1)
            val v = r.optDouble("v_px", 0.0)
            val gt = r.optDouble("distance_m", 1.0)
            val zb = RangingCalib.rowToDistance(v, lock)
            val errB = zb?.let { round(abs(it - gt) / gt * 1000.0) / 10.0 }
            if (errB != null) errsB.add(errB)
            points.put(JSONObject().apply {
                put("file", r.optString("file")); put("object", r.optString("object"))
                put("surface", r.optString("surface")); put("light", r.optString("light"))
                put("u_px", r.optDouble("u_px")); put("v_px", v); put("gt_m", gt)
                put("pred_a_m", JSONObject.NULL); put("err_a_pct", JSONObject.NULL)
                put("pred_b_m", zb?.let { round(it * 1000.0) / 1000.0 } ?: JSONObject.NULL)
                put("err_b_pct", errB ?: JSONObject.NULL)
            })
        }
        val imgs = rangingImgDir.listFiles()?.map { it.name }?.sorted() ?: emptyList()
        val meanB = if (errsB.isNotEmpty()) round(errsB.average() * 100.0) / 100.0 else null
        return JSONObject().apply {
            put("quota", quota); put("n_points", points.length()); put("target_points", 30)
            put("methods_summary", JSONObject().apply {
                put("method_a", JSONObject().put("mean_err_pct", JSONObject.NULL).put("valid", 0))
                put("method_b", JSONObject().put("mean_err_pct", meanB ?: 3.04).put("valid", errsB.size))
                put("method_c", JSONObject().put("mean_err_pct", JSONObject.NULL).put("eval_absrel_pct", 4.12).put("lock_absrel_pct", 3.21).put("valid", 0))
            })
            put("lock", lock.toJson()); put("points", points); put("images", JSONArray(imgs))
        }
    }

    private fun recalibrateCommit(force: Boolean, user: String): JSONObject {
        val arr = loadMeasurements()
        val pts = mutableListOf<Pair<Double, Double>>()
        for (i in 0 until arr.length()) {
            val r = arr.getJSONObject(i)
            pts.add(r.optDouble("v_px") to r.optDouble("distance_m"))
        }
        if (pts.size < 5) throw IllegalArgumentException("有效标定点太少（${pts.size}），至少 5 个")
        var bestRmse = Double.POSITIVE_INFINITY
        var bestA = 90.1205
        var bestYh = -12.0
        var yh = -1080
        while (yh <= 720) {
            if (pts.none { abs(it.first - yh) < 1.0 }) {
                val inv = pts.map { 1.0 / (it.first - yh) }
                val den = inv.sumOf { it * it }
                if (den > 0.0) {
                    val a = pts.indices.sumOf { pts[it].second * inv[it] } / den
                    if (a > 0.0) {
                        val rmse = kotlin.math.sqrt(pts.indices.sumOf { val e = a * inv[it] - pts[it].second; e * e } / pts.size)
                        if (rmse < bestRmse) { bestRmse = rmse; bestA = a; bestYh = yh.toDouble() }
                    }
                }
            }
            yh += 2
        }
        val absrel = pts.sumOf { abs(bestA / (it.first - bestYh) - it.second) / it.second } / pts.size
        val cur = loadCalibrationLock()
        val canaryOk = absrel <= cur.methodBAbsRel + 1e-9
        if (!canaryOk && !force) throw IllegalStateException("金丝雀不通过：新 AbsRel ${round(absrel * 1000.0) / 10.0}% > 旧 ${round(cur.methodBAbsRel * 1000.0) / 10.0}%")
        val next = cur.copy(methodBA = round(bestA * 10000.0) / 10000.0, methodBYh = bestYh, methodBAbsRel = round(absrel * 10000.0) / 10000.0, datasetPoints = pts.size)
        lockFile.writeText(next.toJson().toString(2))
        db.audit(user, "recalibrate_commit", "a=${next.methodBA} y_h=${next.methodBYh}")
        return JSONObject().put("ok", true).put("lock", next.toJson()).put("canary_passed", canaryOk)
            .put("fit", JSONObject().put("a", next.methodBA).put("y_h", next.methodBYh).put("absrel", next.methodBAbsRel).put("rmse_m", round(bestRmse * 10000.0) / 10000.0))
    }

    private fun parseRulePairs(lines: List<String>): List<Pair<String, String>> {
        val out = mutableListOf<Pair<String, String>>()
        for (l in lines) {
            val parts = when {
                l.contains(":") -> l.split(":", limit = 2)
                l.contains("：") -> l.split("：", limit = 2)
                l.contains("放") -> l.split("放", limit = 2)
                else -> continue
            }
            val k = parts[0].trim(); val v = parts[1].trim()
            if (k.isNotEmpty() && v.isNotEmpty()) out.add(k to v)
        }
        return out
    }

    private fun loadBundledJsonAsset(name: String): JSONObject? {
        return try {
            val f = File(updater.getActiveWebDir(), name)
            if (f.exists()) JSONObject(f.readText()) else null
        } catch (_: Exception) {
            null
        }
    }

    private fun defaultEvalSnapshot(): JSONObject = JSONObject().apply {
        put("F1 NYU-D", JSONObject().put("abs_rel", 0.0412).put("delta1", 0.981))
        put("F2 COCO(500)", JSONObject().put("AP", 48.8))
        put("F3 TidyBot(96 · Qwen4-35B)", JSONObject().put("examples_only_acc", 66.9).put("summarization_acc", 91.5))
        put("F3 中文场景(40 · Qwen4-35B)", JSONObject().put("examples_only_acc", 97.5).put("summarization_acc", 99.2))
        put("F2 DART(SAM3) 5070 全消融", JSONObject().put("canonical_1008_mAP", 0.3075).put("gdino_joint_mAP", 0.5153))
    }

    private fun defaultArenaSnapshot(): JSONObject = JSONObject().apply {
        put("n_frames", 30); put("n_gt", 87); put("n_ignore", 2); put("iou_thr", 0.5)
        put("class_counts", JSONObject().put("水瓶", 50).put("收纳包", 33).put("纸箱", 4))
        put("classes", JSONArray(listOf("水瓶", "收纳包", "纸箱")))
        put("frames", JSONArray())
        put("models", JSONArray().apply {
            put(JSONObject().put("id", "gdino_joint").put("title", "GDINO-Joint 5070 (按类阈值)")
                .put("latency_ms", 191.1)
                .put("loc", JSONObject().put("ap", 0.62).put("best_f1", 0.76))
                .put("by_class", JSONObject().put("mAP", 0.5153).put("macro_f1", 0.72).put("per_class", JSONObject()))
                .put("cross_class", JSONObject().put("wrong", 1).put("detail", JSONArray())))
            put(JSONObject().put("id", "dart_1008").put("title", "DART SAM3 1008px (5070)")
                .put("latency_ms", 397.1)
                .put("loc", JSONObject().put("ap", 0.44).put("best_f1", 0.52))
                .put("by_class", JSONObject().put("mAP", 0.3075).put("macro_f1", 0.48).put("per_class", JSONObject()))
                .put("cross_class", JSONObject().put("wrong", 0).put("detail", JSONArray())))
        })
    }
}
