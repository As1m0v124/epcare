package com.epcare.robot.data

import android.content.ContentValues
import org.json.JSONArray
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.UUID
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.round
import kotlin.math.sin

/**
 * 纯 Kotlin LEDGER 3D 空间数学与规范化引擎（与 backend/object_ledger.py 100% 一致，支持 JVM 单元测试）。
 */
object LedgerMath {
    const val DEFAULT_HFOV_RAD = 1.15
    const val DEFAULT_MERGE_RADIUS_M = 0.35
    const val DEFAULT_EMA_ALPHA = 0.35
    const val DEFAULT_MISS_THRESHOLD = 2
    const val DEFAULT_FRUSTUM_MIN_M = 0.45
    const val DEFAULT_FRUSTUM_MAX_M = 1.80
    const val DEFAULT_FRUSTUM_HALF_RATIO = 0.35
    const val DEFAULT_STALE_AFTER_S = 7200.0
    const val DEFAULT_FULL_PATROL_DIST_M = 19.0

    val LABEL_CANONICAL_MAP: Map<String, String> = mapOf(
        "水瓶" to "水瓶", "瓶子" to "水瓶", "饮料瓶" to "水瓶", "塑料瓶" to "水瓶", "矿泉水瓶" to "水瓶",
        "water bottle" to "水瓶", "plastic bottle" to "水瓶", "bottle" to "水瓶", "beverage carton" to "水瓶",
        "收纳包" to "收纳包", "小包" to "收纳包", "拉链包" to "收纳包", "包" to "收纳包", "书包" to "收纳包",
        "pouch" to "收纳包", "zipper case" to "收纳包", "storage bag" to "收纳包", "backpack" to "收纳包", "bag" to "收纳包",
        "纸箱" to "纸箱", "纸盒" to "纸箱", "箱子" to "纸箱", "盒子" to "纸箱", "快递箱" to "纸箱",
        "cardboard box" to "纸箱", "box" to "纸箱", "carton" to "纸箱",
        "收纳盒" to "收纳盒", "收纳箱" to "收纳盒", "storage box" to "收纳盒",
        "药盒" to "药盒", "药" to "药盒", "药品" to "药盒", "pill box" to "药盒", "medicine" to "药盒",
        "电线" to "电线", "充电线" to "电线", "数据线" to "电线", "cable" to "电线", "wire" to "电线",
        "插座" to "插座", "power strip" to "插座",
        "拖鞋" to "拖鞋", "鞋子" to "拖鞋", "slippers" to "拖鞋", "shoe" to "拖鞋",
        "眼镜" to "眼镜", "老花镜" to "眼镜", "glasses" to "眼镜",
        "水杯" to "水杯", "杯子" to "水杯", "cup" to "水杯", "mug" to "水杯",
        "遥控器" to "遥控器", "remote control" to "遥控器",
        "手机" to "手机", "cell phone" to "手机",
        "书" to "书", "book" to "书",
        "垃圾桶" to "垃圾桶", "trash can" to "垃圾桶", "bin" to "垃圾桶",
        "椅子" to "椅子", "chair" to "椅子",
        "地垫" to "地垫", "floor mat" to "地垫"
    )

    val STATUS_ZH = mapOf(
        "present" to "在位",
        "moved_or_cleared" to "已移走/收走",
        "stale" to "超时未复核"
    )

    data class WorldObservation(
        val labelZh: String,
        val score: Double = 0.8,
        val robotXM: Double = 0.0,
        val robotYM: Double = 0.0,
        val robotYawRad: Double = 0.0,
        val distM: Double,
        val bboxCenterUNorm: Double = 0.5,
        val hfovRad: Double = DEFAULT_HFOV_RAD,
        val ts: Double = 0.0,
        val taskId: Int = 0,
        val photoPath: String = "",
        val labelEn: String = "",
        val zM: Double = 0.0
    )

    fun canonicalLabelZh(label: String): String {
        val raw = label.trim()
        if (raw.isEmpty()) return "未知物体"
        val low = raw.lowercase(Locale.US).trim(' ', '.')
        LABEL_CANONICAL_MAP[low]?.let { return it }
        LABEL_CANONICAL_MAP[raw]?.let { return it }
        for (key in LABEL_CANONICAL_MAP.keys.sortedByDescending { it.length }) {
            if (key.length >= 2 && low.contains(key)) return LABEL_CANONICAL_MAP[key]!!
        }
        return raw
    }

    fun wrapRad(rad: Double): Double = ((rad + PI) % (2.0 * PI) + 2.0 * PI) % (2.0 * PI) - PI

    fun projectToWorldXy(obs: WorldObservation): Pair<Double, Double> {
        val bearingRad = -(obs.bboxCenterUNorm - 0.5) * obs.hfovRad
        val worldAngle = obs.robotYawRad + bearingRad
        val wx = obs.robotXM + obs.distM * cos(worldAngle)
        val wy = obs.robotYM + obs.distM * sin(worldAngle)
        return round3(wx) to round3(wy)
    }

    data class FrustumCheck(val inFrustum: Boolean, val distM: Double, val relBearingRad: Double)

    fun isInCameraFrustum(
        objXM: Double,
        objYM: Double,
        robotXM: Double,
        robotYM: Double,
        robotYawRad: Double,
        hfovRad: Double = DEFAULT_HFOV_RAD,
        minDistM: Double = DEFAULT_FRUSTUM_MIN_M,
        maxDistM: Double = DEFAULT_FRUSTUM_MAX_M,
        halfAngleRatio: Double = DEFAULT_FRUSTUM_HALF_RATIO
    ): FrustumCheck {
        val dx = objXM - robotXM
        val dy = objYM - robotYM
        val dist = hypot(dx, dy)
        val bearing = if (dist > 1e-6) wrapRad(atan2(dy, dx) - robotYawRad) else 0.0
        if (dist < minDistM || dist > maxDistM) {
            return FrustumCheck(false, round4(dist), round4(bearing))
        }
        val maxBearing = halfAngleRatio * hfovRad
        return FrustumCheck(abs(bearing) <= maxBearing, round4(dist), round4(bearing))
    }

    private fun round3(v: Double): Double = round(v * 1000.0) / 1000.0
    private fun round4(v: Double): Double = round(v * 10000.0) / 10000.0
}

/**
 * SQLite 持久 3D 物体记忆账本（Android 本地版 LEDGER）。
 */
class ObjectLedger(private val localDb: LocalDb) {
    private val humanFmt = ThreadLocal.withInitial { SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.US) }

    private fun fmtTs(ts: Double): String {
        if (ts <= 0.0) return "未知时间"
        return humanFmt.get()?.format(Date((ts * 1000.0).toLong())) ?: "未知时间"
    }

    private fun inferRoomHint(wx: Double, wy: Double): String {
        var bestDist = Double.POSITIVE_INFINITY
        var bestHint = ""
        localDb.readableDatabase.rawQuery(
            "SELECT l.name, l.x, l.y, r.name FROM landmarks l LEFT JOIN rooms r ON l.room_id = r.id",
            null
        ).use { c ->
            while (c.moveToNext()) {
                val lname = c.getString(0) ?: ""
                val lx = c.getDouble(1)
                val ly = c.getDouble(2)
                val rname = c.getString(3) ?: ""
                val d = hypot(wx - lx, wy - ly)
                if (d < bestDist) {
                    bestDist = d
                    bestHint = (if (rname.isNotEmpty()) "$rname·" else "") +
                        String.format(Locale.US, "%s旁(%.2fm)", lname, d)
                }
            }
        }
        return if (bestDist <= 3.5) bestHint else ""
    }

    fun ingestFrame(
        robotXM: Double,
        robotYM: Double,
        robotYawRad: Double,
        observations: List<LedgerMath.WorldObservation>,
        ts: Double = System.currentTimeMillis() / 1000.0,
        taskId: Int = 0,
        photoPath: String = "",
        hfovRad: Double = LedgerMath.DEFAULT_HFOV_RAD,
        mergeRadiusM: Double = LedgerMath.DEFAULT_MERGE_RADIUS_M,
        emaAlpha: Double = LedgerMath.DEFAULT_EMA_ALPHA,
        missThreshold: Int = LedgerMath.DEFAULT_MISS_THRESHOLD,
        verifyFrustum: Boolean = true
    ): JSONObject {
        val db = localDb.writableDatabase
        val createdIds = mutableListOf<Long>()
        val mergedIds = mutableListOf<Long>()
        val matchedIds = mutableSetOf<Long>()
        val frustumChecked = mutableListOf<Long>()
        val missedIds = mutableListOf<Long>()
        val clearedIds = mutableListOf<Long>()

        data class Row(
            val id: Long,
            val labelZh: String,
            var status: String,
            var xM: Double,
            var yM: Double,
            var zM: Double,
            var roomHint: String,
            var score: Double,
            var obsCount: Int,
            var missStreak: Int
        )

        val byId = linkedMapOf<Long, Row>()
        db.rawQuery("SELECT id, label_zh, status, x_m, y_m, z_m, room_hint, score, obs_count, miss_streak FROM object_ledger ORDER BY id ASC", null).use { c ->
            while (c.moveToNext()) {
                val id = c.getLong(0)
                byId[id] = Row(
                    id = id,
                    labelZh = c.getString(1) ?: "",
                    status = c.getString(2) ?: "present",
                    xM = c.getDouble(3),
                    yM = c.getDouble(4),
                    zM = c.getDouble(5),
                    roomHint = c.getString(6) ?: "",
                    score = c.getDouble(7),
                    obsCount = c.getInt(8),
                    missStreak = c.getInt(9)
                )
            }
        }

        db.beginTransaction()
        try {
            for (obs in observations) {
                val obsTs = if (obs.ts > 0.0) obs.ts else ts
                val obsTask = if (obs.taskId > 0) obs.taskId else taskId
                val obsPhoto = obs.photoPath.ifEmpty { photoPath }
                val canonZh = LedgerMath.canonicalLabelZh(obs.labelZh)
                val (wx, wy) = LedgerMath.projectToWorldXy(obs)
                val wz = round(obs.zM * 1000.0) / 1000.0

                var bestId: Long? = null
                var bestDist = Double.POSITIVE_INFINITY
                for ((oid, row) in byId) {
                    if (oid in matchedIds || row.labelZh != canonZh) continue
                    val d = hypot(wx - row.xM, wy - row.yM)
                    if (d <= mergeRadiusM && d < bestDist) {
                        bestDist = d
                        bestId = oid
                    }
                }

                val targetId: Long
                if (bestId != null) {
                    val row = byId[bestId]!!
                    val newX = round(((1.0 - emaAlpha) * row.xM + emaAlpha * wx) * 1000.0) / 1000.0
                    val newY = round(((1.0 - emaAlpha) * row.yM + emaAlpha * wy) * 1000.0) / 1000.0
                    val newZ = round(((1.0 - emaAlpha) * row.zM + emaAlpha * wz) * 1000.0) / 1000.0
                    val newCount = row.obsCount + 1
                    val newScore = max(row.score, obs.score)
                    val hint = inferRoomHint(newX, newY).ifEmpty { row.roomHint }
                    db.update(
                        "object_ledger",
                        ContentValues().apply {
                            put("status", "present")
                            put("x_m", newX)
                            put("y_m", newY)
                            put("z_m", newZ)
                            put("room_hint", hint)
                            put("score", newScore)
                            put("obs_count", newCount)
                            put("miss_streak", 0)
                            put("last_seen_ts", obsTs)
                            putNull("cleared_ts")
                            put("last_task_id", obsTask)
                            put("last_photo", obsPhoto)
                        },
                        "id=?",
                        arrayOf(bestId.toString())
                    )
                    row.status = "present"; row.xM = newX; row.yM = newY; row.zM = newZ
                    row.roomHint = hint; row.score = newScore; row.obsCount = newCount; row.missStreak = 0
                    matchedIds.add(bestId)
                    mergedIds.add(bestId)
                    targetId = bestId
                } else {
                    val uid = "obj_${UUID.randomUUID().toString().replace("-", "").take(10)}"
                    val hint = inferRoomHint(wx, wy)
                    targetId = db.insert("object_ledger", null, ContentValues().apply {
                        put("object_uid", uid)
                        put("label_zh", canonZh)
                        put("label_en", obs.labelEn)
                        put("status", "present")
                        put("x_m", wx)
                        put("y_m", wy)
                        put("z_m", wz)
                        put("room_hint", hint)
                        put("score", obs.score)
                        put("obs_count", 1)
                        put("miss_streak", 0)
                        put("first_seen_ts", obsTs)
                        put("last_seen_ts", obsTs)
                        putNull("cleared_ts")
                        put("last_task_id", obsTask)
                        put("last_photo", obsPhoto)
                        put("meta_json", "{}")
                    })
                    byId[targetId] = Row(targetId, canonZh, "present", wx, wy, wz, hint, obs.score, 1, 0)
                    matchedIds.add(targetId)
                    createdIds.add(targetId)
                }

                db.insert("object_observations", null, ContentValues().apply {
                    put("object_id", targetId)
                    put("label_zh", canonZh)
                    put("score", obs.score)
                    put("wx_m", wx)
                    put("wy_m", wy)
                    put("wz_m", wz)
                    put("dist_m", obs.distM)
                    put("bbox_u_norm", obs.bboxCenterUNorm)
                    put("robot_x_m", obs.robotXM)
                    put("robot_y_m", obs.robotYM)
                    put("robot_yaw_rad", obs.robotYawRad)
                    put("ts", obsTs)
                    put("task_id", obsTask)
                    put("photo_path", obsPhoto)
                })
            }

            if (verifyFrustum) {
                for ((oid, row) in byId) {
                    if (oid in matchedIds || row.status != "present") continue
                    val check = LedgerMath.isInCameraFrustum(
                        row.xM, row.yM, robotXM, robotYM, robotYawRad, hfovRad = hfovRad
                    )
                    if (!check.inFrustum) continue
                    frustumChecked.add(oid)
                    val newMiss = row.missStreak + 1
                    missedIds.add(oid)
                    if (newMiss >= missThreshold) {
                        db.update(
                            "object_ledger",
                            ContentValues().apply {
                                put("status", "moved_or_cleared")
                                put("miss_streak", newMiss)
                                put("cleared_ts", ts)
                            },
                            "id=?",
                            arrayOf(oid.toString())
                        )
                        clearedIds.add(oid)
                    } else {
                        db.update(
                            "object_ledger",
                            ContentValues().apply { put("miss_streak", newMiss) },
                            "id=?",
                            arrayOf(oid.toString())
                        )
                    }
                }
            }
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
        }

        return JSONObject().apply {
            put("ingested", observations.size)
            put("created_ids", JSONArray(createdIds))
            put("merged_ids", JSONArray(mergedIds))
            put("frustum_checked_ids", JSONArray(frustumChecked))
            put("missed_ids", JSONArray(missedIds))
            put("cleared_ids", JSONArray(clearedIds))
            put("ts", ts)
        }
    }

    fun refreshStale(nowTs: Double = System.currentTimeMillis() / 1000.0): Int {
        val cutoff = nowTs - LedgerMath.DEFAULT_STALE_AFTER_S
        return localDb.writableDatabase.update(
            "object_ledger",
            ContentValues().apply { put("status", "stale") },
            "status='present' AND last_seen_ts < ?",
            arrayOf(cutoff.toString())
        )
    }

    fun listObjects(status: String? = null, label: String? = null): List<JSONObject> {
        val where = mutableListOf<String>()
        val args = mutableListOf<String>()
        if (!status.isNullOrBlank()) {
            where.add("status=?")
            args.add(status.trim())
        }
        if (!label.isNullOrBlank()) {
            where.add("label_zh=?")
            args.add(LedgerMath.canonicalLabelZh(label))
        }
        val sql = "SELECT * FROM object_ledger" +
            (if (where.isNotEmpty()) " WHERE ${where.joinToString(" AND ")}" else "") +
            " ORDER BY last_seen_ts DESC, id DESC"

        val out = mutableListOf<JSONObject>()
        localDb.readableDatabase.rawQuery(sql, args.toTypedArray()).use { c ->
            while (c.moveToNext()) {
                val st = c.getString(c.getColumnIndexOrThrow("status"))
                val firstTs = c.getDouble(c.getColumnIndexOrThrow("first_seen_ts"))
                val lastTs = c.getDouble(c.getColumnIndexOrThrow("last_seen_ts"))
                val clearedIdx = c.getColumnIndexOrThrow("cleared_ts")
                val clearedTs = if (c.isNull(clearedIdx)) null else c.getDouble(clearedIdx)
                out.add(JSONObject().apply {
                    put("id", c.getLong(c.getColumnIndexOrThrow("id")))
                    put("object_uid", c.getString(c.getColumnIndexOrThrow("object_uid")))
                    put("label_zh", c.getString(c.getColumnIndexOrThrow("label_zh")))
                    put("label_en", c.getString(c.getColumnIndexOrThrow("label_en")))
                    put("status", st)
                    put("status_zh", LedgerMath.STATUS_ZH[st] ?: st)
                    put("x_m", c.getDouble(c.getColumnIndexOrThrow("x_m")))
                    put("y_m", c.getDouble(c.getColumnIndexOrThrow("y_m")))
                    put("z_m", c.getDouble(c.getColumnIndexOrThrow("z_m")))
                    put("room_hint", c.getString(c.getColumnIndexOrThrow("room_hint")) ?: "")
                    put("score", c.getDouble(c.getColumnIndexOrThrow("score")))
                    put("obs_count", c.getInt(c.getColumnIndexOrThrow("obs_count")))
                    put("miss_streak", c.getInt(c.getColumnIndexOrThrow("miss_streak")))
                    put("first_seen_ts", firstTs)
                    put("last_seen_ts", lastTs)
                    put("first_seen_str", fmtTs(firstTs))
                    put("last_seen_str", fmtTs(lastTs))
                    put("cleared_str", if (clearedTs != null) fmtTs(clearedTs) else JSONObject.NULL)
                })
            }
        }
        return out
    }

    fun deleteObject(objId: Long): Boolean {
        val db = localDb.writableDatabase
        db.delete("object_observations", "object_id=?", arrayOf(objId.toString()))
        return db.delete("object_ledger", "id=?", arrayOf(objId.toString())) > 0
    }

    fun queryNatural(q: String): JSONObject {
        val query = q.trim()
        val all = listObjects()
        var targetLabel: String? = null
        for (key in LedgerMath.LABEL_CANONICAL_MAP.keys.sortedByDescending { it.length }) {
            if (query.lowercase(Locale.US).contains(key.lowercase(Locale.US))) {
                targetLabel = LedgerMath.LABEL_CANONICAL_MAP[key]
                break
            }
        }
        val matched = if (targetLabel != null) {
            all.filter { it.optString("label_zh") == targetLabel }
        } else {
            all
        }
        if (matched.isEmpty()) {
            return JSONObject().apply {
                put("matched", false)
                put("reply", if (targetLabel != null) "3D 记忆账本中暂未记录「$targetLabel」。" else "3D 记忆账本当前为空。")
                put("objects", JSONArray())
            }
        }
        val top = matched.first()
        val stZh = top.optString("status_zh")
        val hint = top.optString("room_hint").let { if (it.isNotEmpty()) "（$it）" else "" }
        val reply = String.format(
            Locale.US,
            "3D 账本记录：%s #%d 当前【%s】，位于 (%.2fm, %.2fm)%s，累计观测 %d 次（最近 %s）。",
            top.optString("label_zh"), top.optLong("id"), stZh,
            top.optDouble("x_m"), top.optDouble("y_m"), hint,
            top.optInt("obs_count"), top.optString("last_seen_str")
        )
        return JSONObject().apply {
            put("matched", true)
            put("label", targetLabel ?: top.optString("label_zh"))
            put("reply", reply)
            put("recheck_obj_id", top.optLong("id"))
            put("objects", JSONArray(matched))
        }
    }

    fun buildRecheckRoute(
        objId: Long,
        robotXM: Double = 0.0,
        robotYM: Double = 0.0,
        robotYawRad: Double = 0.0,
        standoffM: Double = 0.55
    ): JSONObject? {
        val obj = listObjects().firstOrNull { it.optLong("id") == objId } ?: return null
        val dx = obj.optDouble("x_m") - robotXM
        val dy = obj.optDouble("y_m") - robotYM
        val directDist = hypot(dx, dy)
        val targetYawRad = atan2(dy, dx)
        val deltaDeg = Math.toDegrees(LedgerMath.wrapRad(targetYawRad - robotYawRad))
        val travelDist = max(0.0, directDist - standoffM)
        val steps = JSONArray()
        if (abs(deltaDeg) >= 5.0) {
            steps.put(JSONObject().apply {
                put("action", if (deltaDeg > 0) "turn_left" else "turn_right")
                put("value", round(abs(deltaDeg) * 10.0) / 10.0)
                put("note", "转向目标 ${obj.optString("label_zh")}#$objId")
            })
        }
        if (travelDist >= 0.08) {
            steps.put(JSONObject().apply {
                put("action", "forward")
                put("value", round(travelDist * 100.0) / 100.0)
                put("note", "定向靠近复巡")
            })
        }
        steps.put(JSONObject().put("action", "photo").put("note", "复核 ${obj.optString("label_zh")}#$objId"))
        val savedRatio = ((LedgerMath.DEFAULT_FULL_PATROL_DIST_M - travelDist) / LedgerMath.DEFAULT_FULL_PATROL_DIST_M)
            .coerceIn(0.0, 1.0)
        return JSONObject().apply {
            put("object_id", objId)
            put("label_zh", obj.optString("label_zh"))
            put("direct_dist_m", round(directDist * 100.0) / 100.0)
            put("travel_dist_m", round(travelDist * 100.0) / 100.0)
            put("saved_vs_full_patrol_ratio", round(savedRatio * 1000.0) / 1000.0)
            put("steps", steps)
        }
    }
}
