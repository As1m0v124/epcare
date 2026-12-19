package com.epcare.robot.ep

import org.json.JSONArray
import org.json.JSONObject
import java.io.BufferedReader
import java.io.InputStreamReader
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetSocketAddress
import java.net.Socket
import java.net.SocketTimeoutException
import java.nio.charset.StandardCharsets
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledFuture
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.roundToInt
import kotlin.math.sign
import kotlin.math.sin

/**
 * RoboMaster EP 明文协议格式化工具（纯 Kotlin，便于 JVM 单元测试）。
 *
 * 经官方 RoboMaster Developer Guide 实证校验：
 * - chassis speed x <m/s> y <m/s> z <deg/s>;
 * - chassis move x <m> y <m> z <deg> vxy <m/s> vz <deg/s>;
 * - robotic_arm move x <cm> y <cm>;  (注意：明文协议单位为 cm，需由 mm/10.0 换算!)
 * - robotic_gripper open <1..4>; / close <1..4>;
 * - robot battery ?; / stream on; / stream off;
 */
object EpPlaintextProtocol {
    fun fmtChassisSpeed(x: Double, y: Double, z: Double): String =
        String.format(Locale.US, "chassis speed x %.3f y %.3f z %.2f;", x, y, z)

    fun fmtChassisMove(x: Double, y: Double, z: Double, vxy: Double, vz: Double): String =
        String.format(Locale.US, "chassis move x %.3f y %.3f z %.1f vxy %.2f vz %.1f;", x, y, z, vxy, vz)

    fun fmtArmMoveMm(xMm: Int, yMm: Int): String =
        String.format(Locale.US, "robotic_arm move x %.2f y %.2f;", xMm / 10.0, yMm / 10.0)

    fun powerToGripperLevel(power: Int): Int =
        (((power.coerceIn(1, 100) - 1) / 25) + 1).coerceIn(1, 4)

    fun fmtGripper(action: String, power: Int = 80): String {
        val lvl = powerToGripperLevel(power)
        return when (action.lowercase(Locale.US)) {
            "open" -> "robotic_gripper open $lvl;"
            "close" -> "robotic_gripper close $lvl;"
            else -> "robotic_gripper status ?;"
        }
    }

    data class ChassisPushData(
        val x: Double?,
        val y: Double?,
        val z: Double?,
        val pitch: Double?,
        val roll: Double?,
        val yaw: Double?
    )

    fun parseChassisPush(line: String): ChassisPushData? {
        if (!line.contains("chassis push", ignoreCase = true)) return null
        val posMatch = Regex("""position\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)""").find(line)
        val attMatch = Regex("""attitude\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)""").find(line)
        if (posMatch == null && attMatch == null) return null
        return ChassisPushData(
            x = posMatch?.groupValues?.get(1)?.toDoubleOrNull(),
            y = posMatch?.groupValues?.get(2)?.toDoubleOrNull(),
            z = posMatch?.groupValues?.get(3)?.toDoubleOrNull(),
            pitch = attMatch?.groupValues?.get(1)?.toDoubleOrNull(),
            roll = attMatch?.groupValues?.get(2)?.toDoubleOrNull(),
            yaw = attMatch?.groupValues?.get(3)?.toDoubleOrNull()
        )
    }

    fun wrapDeg(deg: Double): Double = ((deg + 180.0) % 360.0 + 360.0) % 360.0 - 180.0
}

/**
 * 手机独立直连 RoboMaster EP 核心驱动（等价于 Mac :8001 services/control/driver.py + server.py）。
 *
 * 完整支持：
 * - real 模式：手机热点 / AP 直连 EP TCP 40923 + UDP 40924 遥测推送 + TCP 40921 H.264 图传
 * - replay 模式：全功能本地仿真底盘/机械臂/爪子与实时遥测，方便无真机演示与调试
 * - 安全约束：急停 <50ms 锁定（423）、低电 <15% 拒动、有界队列 QMAX=2、20Hz 按住遥控 + TTL 自动停
 */
class EpRobotDriver(
    val videoDecoder: EpVideoDecoder = EpVideoDecoder()
) {
    companion object {
        const val BATTERY_FLOOR = 15
        const val QUEUE_MAX = 2
    }

    // Connection & mode state
    @Volatile var connected: Boolean = false
    @Volatile var mode: String = "replay" // real | replay
    @Volatile var epIp: String? = null
    @Volatile var lastError: String = ""
    @Volatile var estopActive: Boolean = false

    // Tunable safety limits (mirroring services/control/server.py)
    @Volatile var speedLimit: Double = 0.60
    @Volatile var maxMove: Double = 1.00
    @Volatile var armLimitMm: Int = 60
    @Volatile var yawScale: Double = 1.00

    // Telemetry state
    @Volatile var battery: Int? = 88
    @Volatile var chassisX: Double = 0.0
    @Volatile var chassisY: Double = 0.0
    @Volatile var chassisZ: Double = 0.0
    @Volatile var chassisYaw: Double = 0.0
    @Volatile var armXMm: Int = 75
    @Volatile var armYMm: Int = 58
    @Volatile var gripperStatus: String = "opened"
    @Volatile private var lastTelemetryMs: Long = System.currentTimeMillis()

    // Motion & queue guards
    private val activeActions = AtomicInteger(0)
    private val cancelMove = AtomicBoolean(false)
    private val cmdLock = Any()
    private val driveLock = Any()
    private val armLock = Any()

    // Hold-to-drive state
    @Volatile private var driveX: Double = 0.0
    @Volatile private var driveY: Double = 0.0
    @Volatile private var driveZ: Double = 0.0
    @Volatile private var driveActive: Boolean = false
    @Volatile private var driveDeadlineMs: Long = 0L
    @Volatile private var driveSeq: Long = 0L

    // Arm hold state
    @Volatile private var armDxMm: Int = 0
    @Volatile private var armDyMm: Int = 0
    @Volatile private var armHoldActive: Boolean = false
    @Volatile private var armDeadlineMs: Long = 0L

    // TCP 40923 / UDP 40924 resources
    @Volatile private var ctrlSocket: Socket? = null
    @Volatile private var ctrlReader: BufferedReader? = null
    @Volatile private var pushSocket: DatagramSocket? = null
    private val running = AtomicBoolean(true)
    private val scheduler = Executors.newScheduledThreadPool(2)
    @Volatile private var gripperPauseTask: ScheduledFuture<*>? = null

    private val auditRing = CopyOnWriteArrayList<JSONObject>()
    private val tsFmt = ThreadLocal.withInitial { SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss", Locale.US) }

    init {
        startBackgroundLoops()
    }

    private fun startBackgroundLoops() {
        // 20Hz hold-to-drive & replay kinematics loop
        scheduler.scheduleAtFixedRate({
            if (!running.get()) return@scheduleAtFixedRate
            try {
                tickDriveLoop()
            } catch (_: Exception) {
            }
        }, 50, 50, TimeUnit.MILLISECONDS)

        // 10Hz arm hold loop
        scheduler.scheduleAtFixedRate({
            if (!running.get()) return@scheduleAtFixedRate
            try {
                tickArmLoop()
            } catch (_: Exception) {
            }
        }, 100, 100, TimeUnit.MILLISECONDS)

        // 5s battery & keepalive poll for real mode
        scheduler.scheduleAtFixedRate({
            if (!running.get()) return@scheduleAtFixedRate
            if (connected && mode == "real") {
                try {
                    val batResp = sendRawCommand("robot battery ?;", timeoutMs = 800)
                    val pct = batResp?.replace(";", "")?.trim()?.toIntOrNull()
                    if (pct != null && pct in 0..100) {
                        battery = pct
                        lastTelemetryMs = System.currentTimeMillis()
                    }
                } catch (_: Exception) {
                }
            }
        }, 5, 5, TimeUnit.SECONDS)
    }

    private fun recordAudit(event: String, extra: Map<String, Any?> = emptyMap()) {
        val obj = JSONObject().apply {
            put("ts", tsFmt.get()?.format(Date()) ?: "")
            put("event", event)
            extra.forEach { (k, v) -> put(k, v) }
        }
        auditRing.add(obj)
        while (auditRing.size > 120) {
            auditRing.removeAt(0)
        }
    }

    fun recentAudit(limit: Int = 50): List<JSONObject> {
        val snap = auditRing.toList()
        return if (snap.size <= limit) snap else snap.takeLast(limit)
    }

    fun stateJson(): JSONObject {
        val ageS = ((System.currentTimeMillis() - lastTelemetryMs) / 1000.0).coerceAtLeast(0.0)
        return JSONObject().apply {
            put("connected", connected)
            put("mode", mode)
            put("ep_ip", epIp ?: JSONObject.NULL)
            put("estop", estopActive)
            put("battery", battery ?: JSONObject.NULL)
            put("speed_limit", speedLimit)
            put("max_move", maxMove)
            put("arm_limit_mm", armLimitMm)
            put("yaw_scale", yawScale)
            put("chassis_pos", JSONArray(listOf(round3(chassisX), round3(chassisY), round3(chassisZ))))
            put("chassis_yaw", round2(chassisYaw))
            put("arm_pos", JSONArray(listOf(armXMm, armYMm)))
            put("gripper_status", gripperStatus)
            put("queue_size", activeActions.get())
            put("telemetry_age_s", round1(ageS))
            put("video_frames", videoDecoder.frameCount())
            put("last_error", lastError)
        }
    }

    fun getFrameJpeg(): ByteArray =
        videoDecoder.getLatestJpegOrFallback(
            mode = mode,
            connected = connected,
            battery = battery,
            yawDeg = chassisYaw,
            posX = chassisX,
            posY = chassisY,
            estop = estopActive,
            epIp = epIp
        )

    @Throws(IllegalStateException::class)
    fun connect(reqMode: String, targetIp: String? = null): JSONObject {
        disconnect()
        val m = reqMode.trim().lowercase(Locale.US)
        if (m == "replay") {
            mode = "replay"
            epIp = null
            connected = true
            battery = 92
            lastError = ""
            lastTelemetryMs = System.currentTimeMillis()
            recordAudit("connect", mapOf("mode" to "replay"))
            return stateJson()
        }

        // Real mode: use explicit IP or auto-discover on hotspot/AP
        val resolvedIp = if (!targetIp.isNullOrBlank()) {
            targetIp.trim()
        } else {
            val discovered = EpDiscovery.discoverRobots(
                extraHints = listOfNotNull(epIp),
                scanSubnet = true
            )
            discovered.firstOrNull()?.ip
                ?: throw IllegalStateException("未在热点或 AP 中发现 RoboMaster EP，请先完成「📡热点配网」或手动填写小车 IP")
        }

        synchronized(cmdLock) {
            val s = Socket()
            s.connect(InetSocketAddress(resolvedIp, EpDiscovery.EP_CTRL_PORT), 3000)
            s.soTimeout = 2500
            s.tcpNoDelay = true
            ctrlSocket = s
            ctrlReader = BufferedReader(InputStreamReader(s.getInputStream(), StandardCharsets.US_ASCII))
        }

        val cmdAck = sendRawCommand("command;", timeoutMs = 2000)
        if (cmdAck == null) {
            closeRealSockets()
            throw IllegalStateException("连接到 $resolvedIp:40923 后未收到 command; 响应")
        }

        epIp = resolvedIp
        mode = "real"
        connected = true
        lastError = ""
        lastTelemetryMs = System.currentTimeMillis()

        // Query initial battery & arm position, enable push telemetry and video stream
        val batResp = sendRawCommand("robot battery ?;", timeoutMs = 1200)
        batResp?.replace(";", "")?.trim()?.toIntOrNull()?.let { battery = it }
        sendRawCommand("chassis push position on pfreq 20 attitude on afreq 20;", timeoutMs = 1200)
        sendRawCommand("stream on;", timeoutMs = 1500)

        startUdpPushListener()
        videoDecoder.start(resolvedIp, EpDiscovery.EP_VIDEO_PORT)

        recordAudit("connect", mapOf("mode" to "real", "ip" to resolvedIp, "ack" to cmdAck))
        return stateJson()
    }

    fun disconnect() {
        stopDrive(null)
        stopArm()
        cancelMove.set(true)
        if (connected && mode == "real") {
            try {
                sendRawCommand("chassis speed x 0 y 0 z 0;", timeoutMs = 400)
                sendRawCommand("stream off;", timeoutMs = 400)
                sendRawCommand("quit;", timeoutMs = 400)
            } catch (_: Exception) {
            }
        }
        closeRealSockets()
        videoDecoder.stop()
        connected = false
        recordAudit("disconnect", mapOf("mode" to mode))
    }

    private fun closeRealSockets() {
        synchronized(cmdLock) {
            try { ctrlReader?.close() } catch (_: Exception) {}
            try { ctrlSocket?.close() } catch (_: Exception) {}
            ctrlReader = null
            ctrlSocket = null
        }
        try { pushSocket?.close() } catch (_: Exception) {}
        pushSocket = null
    }

    private fun startUdpPushListener() {
        try { pushSocket?.close() } catch (_: Exception) {}
        val t = Thread({
            var sock: DatagramSocket? = null
            try {
                sock = DatagramSocket(EpDiscovery.EP_PUSH_PORT).apply {
                    reuseAddress = true
                    soTimeout = 1000
                }
                pushSocket = sock
                val buf = ByteArray(1024)
                while (connected && mode == "real") {
                    val pkt = DatagramPacket(buf, buf.size)
                    try {
                        sock.receive(pkt)
                    } catch (_: SocketTimeoutException) {
                        continue
                    }
                    val text = String(buf, 0, pkt.length, StandardCharsets.US_ASCII)
                    val parsed = EpPlaintextProtocol.parseChassisPush(text)
                    if (parsed != null) {
                        parsed.x?.let { chassisX = it }
                        parsed.y?.let { chassisY = it }
                        parsed.z?.let { chassisZ = it }
                        parsed.yaw?.let { chassisYaw = it }
                        lastTelemetryMs = System.currentTimeMillis()
                    }
                }
            } catch (_: Exception) {
            } finally {
                try { sock?.close() } catch (_: Exception) {}
                if (pushSocket === sock) pushSocket = null
            }
        }, "ep-udp-push").apply { isDaemon = true }
        t.start()
    }

    fun sendRawCommand(cmd: String, timeoutMs: Int = 1500): String? {
        synchronized(cmdLock) {
            val s = ctrlSocket ?: return null
            if (s.isClosed || !s.isConnected) return null
            return try {
                s.soTimeout = timeoutMs
                val payload = if (cmd.endsWith(";")) cmd else "$cmd;"
                s.getOutputStream().write(payload.toByteArray(StandardCharsets.US_ASCII))
                s.getOutputStream().flush()
                val buf = ByteArray(256)
                val n = s.getInputStream().read(buf)
                if (n > 0) String(buf, 0, n, StandardCharsets.US_ASCII).trim() else ""
            } catch (e: Exception) {
                lastError = "命令失败 ($cmd): ${e.message}"
                null
            }
        }
    }

    private fun checkCanMove() {
        if (!connected) throw IllegalStateException("机器人未连接（先连接真机或 replay）")
        if (estopActive) throw EStopException("当前处于急停状态（HTTP 423），请先解除急停")
        val bat = battery
        if (bat != null && bat < BATTERY_FLOOR) {
            throw IllegalStateException("电量过低（$bat% < $BATTERY_FLOOR%），拒绝运动")
        }
    }

    fun estop(): JSONObject {
        estopActive = true
        cancelMove.set(true)
        synchronized(driveLock) {
            driveX = 0.0
            driveY = 0.0
            driveZ = 0.0
            driveActive = false
        }
        synchronized(armLock) {
            armDxMm = 0
            armDyMm = 0
            armHoldActive = false
        }
        if (connected && mode == "real") {
            Thread({
                sendRawCommand("chassis speed x 0 y 0 z 0;", timeoutMs = 400)
            }, "ep-estop-send").start()
        }
        recordAudit("estop", mapOf("mode" to mode))
        return stateJson()
    }

    fun clearEstop(): JSONObject {
        estopActive = false
        cancelMove.set(false)
        recordAudit("clear_estop", mapOf("mode" to mode))
        return stateJson()
    }

    fun stop(): JSONObject {
        cancelMove.set(true)
        stopDrive(null)
        stopArm()
        if (connected && mode == "real") {
            sendRawCommand("chassis speed x 0 y 0 z 0;", timeoutMs = 500)
        }
        recordAudit("stop", mapOf("mode" to mode))
        return JSONObject().put("ok", true)
    }

    fun updateLimits(
        speedLimit: Double? = null,
        maxMove: Double? = null,
        armLimitMm: Int? = null,
        yawScale: Double? = null
    ): JSONObject {
        speedLimit?.let { this.speedLimit = it.coerceIn(0.1, 1.0) }
        maxMove?.let { this.maxMove = it.coerceIn(0.1, 2.0) }
        armLimitMm?.let { this.armLimitMm = it.coerceIn(10, 120) }
        yawScale?.let { this.yawScale = it.coerceIn(0.80, 1.35) }
        recordAudit("set_limits", mapOf(
            "speed_limit" to this.speedLimit,
            "max_move" to this.maxMove,
            "arm_limit_mm" to this.armLimitMm,
            "yaw_scale" to this.yawScale
        ))
        return stateJson()
    }

    fun driveHold(x: Double, y: Double, z: Double, seq: Long? = null): JSONObject {
        checkCanMove()
        val cx = x.coerceIn(-speedLimit, speedLimit)
        val cy = y.coerceIn(-speedLimit, speedLimit)
        val cz = z.coerceIn(-120.0, 120.0)
        synchronized(driveLock) {
            if (seq != null && seq < driveSeq) {
                return JSONObject().put("ok", true).put("stale", true)
            }
            if (seq != null) driveSeq = seq
            driveX = cx
            driveY = cy
            driveZ = cz
            driveActive = (cx != 0.0 || cy != 0.0 || cz != 0.0)
            driveDeadlineMs = System.currentTimeMillis() + 1000L
        }
        return JSONObject().put("ok", true).put("x", cx).put("y", cy).put("z", cz)
    }

    fun stopDrive(seq: Long? = null): JSONObject {
        synchronized(driveLock) {
            if (seq != null && seq < driveSeq) {
                return JSONObject().put("ok", true).put("stale", true)
            }
            if (seq != null) driveSeq = seq
            driveX = 0.0
            driveY = 0.0
            driveZ = 0.0
            driveActive = false
        }
        if (connected && mode == "real") {
            sendRawCommand("chassis speed x 0 y 0 z 0;", timeoutMs = 400)
        }
        return JSONObject().put("ok", true)
    }

    private fun tickDriveLoop() {
        var active: Boolean
        var vx: Double
        var vy: Double
        var vz: Double
        var ttlExpired = false
        synchronized(driveLock) {
            active = driveActive
            if (active && System.currentTimeMillis() > driveDeadlineMs) {
                driveX = 0.0
                driveY = 0.0
                driveZ = 0.0
                driveActive = false
                active = false
                ttlExpired = true
            }
            vx = driveX
            vy = driveY
            vz = driveZ
        }
        if (!connected || estopActive) return

        if (ttlExpired) {
            if (mode == "real") sendRawCommand("chassis speed x 0 y 0 z 0;", timeoutMs = 300)
            recordAudit("drive_ttl_stop", mapOf("mode" to mode))
            return
        }
        if (!active) return

        if (mode == "real") {
            sendRawCommand(EpPlaintextProtocol.fmtChassisSpeed(vx, vy, vz), timeoutMs = 300)
        } else {
            val dt = 0.05
            val yawRad = Math.toRadians(-chassisYaw)
            chassisX += (vx * cos(yawRad) - (-vy) * sin(yawRad)) * dt
            chassisY += (vx * sin(yawRad) + (-vy) * cos(yawRad)) * dt
            chassisYaw = EpPlaintextProtocol.wrapDeg(chassisYaw + vz * dt)
            lastTelemetryMs = System.currentTimeMillis()
        }
    }

    fun armHold(dxMm: Int, dyMm: Int): JSONObject {
        checkCanMove()
        synchronized(armLock) {
            armDxMm = dxMm.coerceIn(-armLimitMm, armLimitMm)
            armDyMm = dyMm.coerceIn(-armLimitMm, armLimitMm)
            armHoldActive = (armDxMm != 0 || armDyMm != 0)
            armDeadlineMs = System.currentTimeMillis() + 1000L
        }
        return JSONObject().put("ok", true)
    }

    fun stopArm(): JSONObject {
        synchronized(armLock) {
            armDxMm = 0
            armDyMm = 0
            armHoldActive = false
        }
        return JSONObject().put("ok", true)
    }

    private fun tickArmLoop() {
        var active: Boolean
        var dx: Int
        var dy: Int
        synchronized(armLock) {
            active = armHoldActive
            if (active && System.currentTimeMillis() > armDeadlineMs) {
                armDxMm = 0
                armDyMm = 0
                armHoldActive = false
                active = false
            }
            dx = armDxMm
            dy = armDyMm
        }
        if (!active || !connected || estopActive) return
        if (mode == "real") {
            sendRawCommand(EpPlaintextProtocol.fmtArmMoveMm(dx, dy), timeoutMs = 500)
        } else {
            armXMm = (armXMm + dx).coerceIn(50, 220)
            armYMm = (armYMm + dy).coerceIn(-60, 120)
            lastTelemetryMs = System.currentTimeMillis()
        }
    }

    fun armMove(xMm: Int, yMm: Int): JSONObject {
        checkCanMove()
        val cx = xMm.coerceIn(-armLimitMm, armLimitMm)
        val cy = yMm.coerceIn(-armLimitMm, armLimitMm)
        if (mode == "real") {
            sendRawCommand(EpPlaintextProtocol.fmtArmMoveMm(cx, cy), timeoutMs = 3000)
        }
        armXMm = (armXMm + cx).coerceIn(50, 220)
        armYMm = (armYMm + cy).coerceIn(-60, 120)
        lastTelemetryMs = System.currentTimeMillis()
        recordAudit("arm", mapOf("mode" to mode, "x_mm" to cx, "y_mm" to cy))
        return JSONObject().put("ok", true).put("arm_pos", JSONArray(listOf(armXMm, armYMm)))
    }

    fun grab(action: String, power: Int = 80): JSONObject {
        checkCanMove()
        val act = action.trim().lowercase(Locale.US)
        val pwr = power.coerceIn(10, 100)
        gripperPauseTask?.cancel(false)
        var sdkOk = true
        if (mode == "real") {
            val resp = sendRawCommand(EpPlaintextProtocol.fmtGripper(act, pwr), timeoutMs = 1500)
            sdkOk = resp != null
            if (act == "open" || act == "close") {
                gripperPauseTask = scheduler.schedule({
                    if (connected && mode == "real") {
                        sendRawCommand("robotic_gripper status ?;", timeoutMs = 500)
                    }
                }, 1500, TimeUnit.MILLISECONDS)
            }
        }
        gripperStatus = when (act) {
            "open" -> "opened"
            "close" -> "closed"
            else -> "normal"
        }
        lastTelemetryMs = System.currentTimeMillis()
        recordAudit("grab", mapOf("mode" to mode, "action" to act, "power" to pwr, "sdk_ok" to sdkOk))
        return JSONObject().put("ok", sdkOk).put("gripper_status", gripperStatus)
    }

    fun move(
        x: Double = 0.0,
        y: Double = 0.0,
        z: Double = 0.0,
        speed: Double? = null,
        zSpeed: Double? = null,
        targetYaw: Double? = null
    ): JSONObject {
        checkCanMove()
        if (abs(x) > maxMove || abs(y) > maxMove) {
            throw IllegalArgumentException("单步平移超过限幅 ±${maxMove}m")
        }
        if (activeActions.incrementAndGet() > QUEUE_MAX) {
            activeActions.decrementAndGet()
            throw IllegalStateException("动作队列已满（QMAX=$QUEUE_MAX），请稍候")
        }
        cancelMove.set(false)
        try {
            val vxy = (speed ?: speedLimit).coerceIn(0.10, speedLimit)
            val vz = (zSpeed ?: 60.0).coerceIn(15.0, 120.0)
            val scaledZ = z * yawScale

            if (mode == "replay") {
                val dist = hypot(x, y)
                val durMs = ((dist / vxy + abs(scaledZ) / vz) * 400.0).toLong().coerceIn(80L, 1200L)
                val steps = 8
                val stepMs = durMs / steps
                for (i in 1..steps) {
                    if (cancelMove.get() || estopActive) break
                    Thread.sleep(stepMs)
                    val yawRad = Math.toRadians(-chassisYaw)
                    val dxStep = x / steps
                    val dyStep = -y / steps // y>0 right => right-handed -y
                    chassisX += dxStep * cos(yawRad) - dyStep * sin(yawRad)
                    chassisY += dxStep * sin(yawRad) + dyStep * cos(yawRad)
                    chassisYaw = EpPlaintextProtocol.wrapDeg(chassisYaw - scaledZ / steps)
                    lastTelemetryMs = System.currentTimeMillis()
                }
                if (targetYaw != null && !cancelMove.get() && !estopActive) {
                    chassisYaw = EpPlaintextProtocol.wrapDeg(targetYaw)
                }
                recordAudit("move", mapOf("mode" to "replay", "x" to x, "y" to y, "z" to z))
                return JSONObject().put("ok", !cancelMove.get() && !estopActive)
                    .put("chassis_pos", JSONArray(listOf(round3(chassisX), round3(chassisY), round3(chassisZ))))
                    .put("chassis_yaw", round2(chassisYaw))
            }

            // Real EP mode: closed-loop linear translate or rotate using chassis speed + telemetry
            if (abs(x) > 1e-3 || abs(y) > 1e-3) {
                executeRealTranslate(x, y, vxy, targetYaw)
            }
            if (abs(scaledZ) > 0.5 && !cancelMove.get() && !estopActive) {
                executeRealRotate(scaledZ, vz)
            }
            recordAudit("move", mapOf("mode" to "real", "x" to x, "y" to y, "z" to z))
            return JSONObject().put("ok", !cancelMove.get() && !estopActive)
                .put("chassis_pos", JSONArray(listOf(round3(chassisX), round3(chassisY), round3(chassisZ))))
                .put("chassis_yaw", round2(chassisYaw))
        } finally {
            activeActions.decrementAndGet()
        }
    }

    private fun executeRealTranslate(x: Double, y: Double, vxy: Double, targetYaw: Double?) {
        val dist = hypot(x, y)
        val startX = chassisX
        val startY = chassisY
        val refYaw = targetYaw ?: chassisYaw
        val ux = x / dist
        val uy = y / dist
        val estDurMs = ((dist / vxy) * 1000.0).toLong().coerceIn(150L, 12_000L)
        val deadline = System.currentTimeMillis() + estDurMs + 1500L
        val hasFreshOdom = (System.currentTimeMillis() - lastTelemetryMs) < 1200L

        if (!hasFreshOdom) {
            // Fallback to native chassis move when UDP push isn't active
            sendRawCommand(EpPlaintextProtocol.fmtChassisMove(x, y, 0.0, vxy, 45.0), timeoutMs = 4000)
            val waitEnd = System.currentTimeMillis() + estDurMs
            while (System.currentTimeMillis() < waitEnd && !cancelMove.get() && !estopActive) {
                Thread.sleep(40)
            }
            sendRawCommand("chassis speed x 0 y 0 z 0;", timeoutMs = 400)
            return
        }

        while (System.currentTimeMillis() < deadline && !cancelMove.get() && !estopActive) {
            val traveled = hypot(chassisX - startX, chassisY - startY)
            val rem = dist - traveled
            if (rem <= 0.015) break
            val speedScale = if (rem < 0.15) (rem / 0.15).coerceIn(0.35, 1.0) else 1.0
            val vx = ux * vxy * speedScale
            val vy = uy * vxy * speedScale
            val yawErr = EpPlaintextProtocol.wrapDeg(refYaw - chassisYaw)
            val vz = (yawErr * 1.4).coerceIn(-25.0, 25.0)
            sendRawCommand(EpPlaintextProtocol.fmtChassisSpeed(vx, vy, vz), timeoutMs = 300)
            Thread.sleep(45)
        }
        sendRawCommand("chassis speed x 0 y 0 z 0;", timeoutMs = 400)
    }

    private fun executeRealRotate(zDeg: Double, vzMax: Double) {
        // Note: driver.py convention: z > 0 = CCW left turn (-z_speed in drive_speed), z < 0 = CW right (+z_speed)
        val startYaw = chassisYaw
        val targetYaw = EpPlaintextProtocol.wrapDeg(startYaw - zDeg)
        val estDurMs = ((abs(zDeg) / vzMax) * 1000.0).toLong().coerceIn(150L, 10_000L)
        val hasFreshOdom = (System.currentTimeMillis() - lastTelemetryMs) < 1200L

        if (!hasFreshOdom) {
            sendRawCommand(EpPlaintextProtocol.fmtChassisMove(0.0, 0.0, zDeg, 0.2, vzMax), timeoutMs = 4000)
            val waitEnd = System.currentTimeMillis() + estDurMs
            while (System.currentTimeMillis() < waitEnd && !cancelMove.get() && !estopActive) {
                Thread.sleep(40)
            }
            sendRawCommand("chassis speed x 0 y 0 z 0;", timeoutMs = 400)
            return
        }

        val deadline = System.currentTimeMillis() + estDurMs + 1800L
        while (System.currentTimeMillis() < deadline && !cancelMove.get() && !estopActive) {
            val err = EpPlaintextProtocol.wrapDeg(targetYaw - chassisYaw)
            if (abs(err) <= 1.8) break
            val mag = (abs(err) * 1.8).coerceIn(15.0, vzMax)
            val vz = sign(err) * mag
            sendRawCommand(EpPlaintextProtocol.fmtChassisSpeed(0.0, 0.0, vz), timeoutMs = 300)
            Thread.sleep(45)
        }
        sendRawCommand("chassis speed x 0 y 0 z 0;", timeoutMs = 400)
    }

    fun shutdown() {
        running.set(false)
        disconnect()
        scheduler.shutdownNow()
    }

    private fun round1(v: Double): Double = (v * 10.0).roundToInt() / 10.0
    private fun round2(v: Double): Double = (v * 100.0).roundToInt() / 100.0
    private fun round3(v: Double): Double = (v * 1000.0).roundToInt() / 1000.0
}

class EStopException(message: String) : IllegalStateException(message)
