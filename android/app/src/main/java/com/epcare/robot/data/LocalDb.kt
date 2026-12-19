package com.epcare.robot.data

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import org.json.JSONArray
import org.json.JSONObject
import java.security.SecureRandom
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import javax.crypto.SecretKeyFactory
import javax.crypto.spec.PBEKeySpec

/**
 * 本地 SQLite 数据库，与 backend/db.py 11 张表结构完全对齐：
 * users, rooms, landmarks, tasks, alerts, rules, rule_corrections, rule_versions,
 * audit, object_ledger, object_observations。
 */
class LocalDb(context: Context) : SQLiteOpenHelper(context, "epcare.db", null, 1) {

    private val tsFmt = ThreadLocal.withInitial { SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss", Locale.US) }

    fun now(): String = tsFmt.get()?.format(Date()) ?: ""

    override fun onCreate(db: SQLiteDatabase) {
        val statements = listOf(
            """CREATE TABLE IF NOT EXISTS users(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE, salt TEXT, pwd_hash TEXT, role TEXT, created TEXT)""",
            """CREATE TABLE IF NOT EXISTS rooms(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE, note TEXT, created TEXT)""",
            """CREATE TABLE IF NOT EXISTS landmarks(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                room_id INTEGER, name TEXT, tag_id TEXT, x REAL, y REAL, created TEXT)""",
            """CREATE TABLE IF NOT EXISTS tasks(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT, payload TEXT, status TEXT, result TEXT,
                created_by TEXT, created TEXT, finished TEXT)""",
            """CREATE TABLE IF NOT EXISTS alerts(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                room_id INTEGER, kind TEXT, description TEXT, photo TEXT,
                status TEXT, created TEXT, resolved_by TEXT, resolved_at TEXT)""",
            """CREATE TABLE IF NOT EXISTS rules(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                household TEXT, examples TEXT, rules_text TEXT, created TEXT)""",
            """CREATE TABLE IF NOT EXISTS rule_corrections(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                household TEXT, item TEXT, predicted_place TEXT, correct_place TEXT,
                seen_count INTEGER DEFAULT 1, promoted INTEGER DEFAULT 0,
                created TEXT, updated TEXT)""",
            """CREATE TABLE IF NOT EXISTS rule_versions(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                household TEXT, version INTEGER, mapping_json TEXT, rules_text TEXT,
                canary_acc REAL, active INTEGER DEFAULT 0, note TEXT, created TEXT)""",
            """CREATE TABLE IF NOT EXISTS audit(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT, user TEXT, action TEXT, detail TEXT)""",
            """CREATE TABLE IF NOT EXISTS object_ledger(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                object_uid TEXT UNIQUE,
                label_zh TEXT NOT NULL,
                label_en TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'present',
                x_m REAL NOT NULL,
                y_m REAL NOT NULL,
                z_m REAL NOT NULL DEFAULT 0.0,
                room_hint TEXT DEFAULT '',
                score REAL DEFAULT 0.0,
                obs_count INTEGER DEFAULT 1,
                miss_streak INTEGER DEFAULT 0,
                first_seen_ts REAL NOT NULL,
                last_seen_ts REAL NOT NULL,
                cleared_ts REAL,
                last_task_id INTEGER DEFAULT 0,
                last_photo TEXT DEFAULT '',
                meta_json TEXT DEFAULT '{}')""",
            """CREATE TABLE IF NOT EXISTS object_observations(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                object_id INTEGER NOT NULL,
                label_zh TEXT NOT NULL,
                score REAL DEFAULT 0.0,
                wx_m REAL NOT NULL,
                wy_m REAL NOT NULL,
                wz_m REAL NOT NULL DEFAULT 0.0,
                dist_m REAL NOT NULL,
                bbox_u_norm REAL NOT NULL,
                robot_x_m REAL NOT NULL,
                robot_y_m REAL NOT NULL,
                robot_yaw_rad REAL NOT NULL,
                ts REAL NOT NULL,
                task_id INTEGER DEFAULT 0,
                photo_path TEXT DEFAULT '')""",
            "CREATE INDEX IF NOT EXISTS idx_object_ledger_status ON object_ledger(status)",
            "CREATE INDEX IF NOT EXISTS idx_object_ledger_label ON object_ledger(label_zh)",
            "CREATE INDEX IF NOT EXISTS idx_object_obs_object_id ON object_observations(object_id)"
        )
        statements.forEach { db.execSQL(it) }
        seedDefaults(db)
    }

    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) {
        onCreate(db)
    }

    private fun seedDefaults(db: SQLiteDatabase) {
        addUserInternal(db, "admin", "admin123", "admin")
        addUserInternal(db, "caregiver1", "care123", "caregiver")
        addUserInternal(db, "family1", "family123", "family")

        db.rawQuery("SELECT COUNT(*) FROM rooms", null).use { c ->
            if (c.moveToFirst() && c.getInt(0) == 0) {
                val rid = db.insert("rooms", null, ContentValues().apply {
                    put("name", "客厅")
                    put("note", "演示房间")
                    put("created", now())
                })
                val defaults = listOf(
                    Triple("沙发", "TAG-SOFA", 0.0),
                    Triple("电视柜", "TAG-TV", 1.5),
                    Triple("门口", "TAG-DOOR", 3.0)
                )
                for ((name, tag, x) in defaults) {
                    db.insert("landmarks", null, ContentValues().apply {
                        put("room_id", rid)
                        put("name", name)
                        put("tag_id", tag)
                        put("x", x)
                        put("y", 0.0)
                        put("created", now())
                    })
                }
            }
        }
    }

    private fun hashPwd(saltHex: String, pwd: String): String {
        val salt = ByteArray(saltHex.length / 2) { i ->
            saltHex.substring(i * 2, i * 2 + 2).toInt(16).toByte()
        }
        val spec = PBEKeySpec(pwd.toCharArray(), salt, 30_000, 256)
        val skf = SecretKeyFactory.getInstance("PBKDF2WithHmacSHA256")
        return skf.generateSecret(spec).encoded.joinToString("") { "%02x".format(it) }
    }

    private fun addUserInternal(db: SQLiteDatabase, username: String, pwd: String, role: String) {
        val saltBytes = ByteArray(8).also { SecureRandom().nextBytes(it) }
        val saltHex = saltBytes.joinToString("") { "%02x".format(it) }
        db.insertWithOnConflict(
            "users", null,
            ContentValues().apply {
                put("username", username)
                put("salt", saltHex)
                put("pwd_hash", hashPwd(saltHex, pwd))
                put("role", role)
                put("created", now())
            },
            SQLiteDatabase.CONFLICT_IGNORE
        )
    }

    data class UserRecord(val username: String, val role: String)

    fun checkUser(username: String, pwd: String): UserRecord? {
        readableDatabase.rawQuery(
            "SELECT username, salt, pwd_hash, role FROM users WHERE username=?",
            arrayOf(username)
        ).use { c ->
            if (!c.moveToFirst()) return null
            val salt = c.getString(1) ?: return null
            val expected = c.getString(2) ?: return null
            val role = c.getString(3) ?: "family"
            return if (hashPwd(salt, pwd) == expected) UserRecord(username, role) else null
        }
    }

    fun audit(user: String, action: String, detail: String = "") {
        writableDatabase.insert("audit", null, ContentValues().apply {
            put("ts", now())
            put("user", user)
            put("action", action)
            put("detail", detail)
        })
    }

    fun listAudit(limit: Int = 100): JSONArray {
        val arr = JSONArray()
        readableDatabase.rawQuery("SELECT * FROM audit ORDER BY id DESC LIMIT ?", arrayOf(limit.toString())).use { c ->
            while (c.moveToNext()) {
                arr.put(JSONObject().apply {
                    put("id", c.getLong(c.getColumnIndexOrThrow("id")))
                    put("ts", c.getString(c.getColumnIndexOrThrow("ts")))
                    put("user", c.getString(c.getColumnIndexOrThrow("user")))
                    put("action", c.getString(c.getColumnIndexOrThrow("action")))
                    put("detail", c.getString(c.getColumnIndexOrThrow("detail")))
                })
            }
        }
        return arr
    }

    fun listRooms(): JSONArray {
        val arr = JSONArray()
        readableDatabase.rawQuery("SELECT * FROM rooms ORDER BY id", null).use { c ->
            while (c.moveToNext()) {
                val rid = c.getLong(c.getColumnIndexOrThrow("id"))
                val lms = JSONArray()
                readableDatabase.rawQuery(
                    "SELECT * FROM landmarks WHERE room_id=? ORDER BY id",
                    arrayOf(rid.toString())
                ).use { lc ->
                    while (lc.moveToNext()) {
                        lms.put(JSONObject().apply {
                            put("id", lc.getLong(lc.getColumnIndexOrThrow("id")))
                            put("room_id", rid)
                            put("name", lc.getString(lc.getColumnIndexOrThrow("name")))
                            put("tag_id", lc.getString(lc.getColumnIndexOrThrow("tag_id")))
                            put("x", lc.getDouble(lc.getColumnIndexOrThrow("x")))
                            put("y", lc.getDouble(lc.getColumnIndexOrThrow("y")))
                            put("created", lc.getString(lc.getColumnIndexOrThrow("created")))
                        })
                    }
                }
                arr.put(JSONObject().apply {
                    put("id", rid)
                    put("name", c.getString(c.getColumnIndexOrThrow("name")))
                    put("note", c.getString(c.getColumnIndexOrThrow("note")))
                    put("created", c.getString(c.getColumnIndexOrThrow("created")))
                    put("landmarks", lms)
                })
            }
        }
        return arr
    }

    fun addRoom(name: String, note: String): Long {
        val id = writableDatabase.insert("rooms", null, ContentValues().apply {
            put("name", name)
            put("note", note)
            put("created", now())
        })
        if (id < 0) throw IllegalArgumentException("房间已存在")
        return id
    }

    fun addLandmark(roomId: Long, name: String, tagId: String, x: Double, y: Double): Long {
        return writableDatabase.insert("landmarks", null, ContentValues().apply {
            put("room_id", roomId)
            put("name", name)
            put("tag_id", tagId)
            put("x", x)
            put("y", y)
            put("created", now())
        })
    }

    fun createTask(kind: String, payloadJson: String, status: String, resultJson: String, user: String, finished: String? = null): Long {
        return writableDatabase.insert("tasks", null, ContentValues().apply {
            put("kind", kind)
            put("payload", payloadJson)
            put("status", status)
            put("result", resultJson)
            put("created_by", user)
            put("created", now())
            if (finished != null) put("finished", finished)
        })
    }

    fun updateTask(id: Long, status: String, resultJson: String) {
        writableDatabase.update(
            "tasks",
            ContentValues().apply {
                put("status", status)
                put("result", resultJson)
                put("finished", now())
            },
            "id=?",
            arrayOf(id.toString())
        )
    }

    fun getTask(id: Long): JSONObject? {
        readableDatabase.rawQuery("SELECT * FROM tasks WHERE id=?", arrayOf(id.toString())).use { c ->
            if (!c.moveToFirst()) return null
            return taskCursorToJson(c)
        }
    }

    fun listTasks(limit: Int = 50): JSONArray {
        val arr = JSONArray()
        readableDatabase.rawQuery("SELECT * FROM tasks ORDER BY id DESC LIMIT ?", arrayOf(limit.toString())).use { c ->
            while (c.moveToNext()) arr.put(taskCursorToJson(c))
        }
        return arr
    }

    private fun taskCursorToJson(c: android.database.Cursor): JSONObject = JSONObject().apply {
        put("id", c.getLong(c.getColumnIndexOrThrow("id")))
        put("kind", c.getString(c.getColumnIndexOrThrow("kind")))
        put("payload", c.getString(c.getColumnIndexOrThrow("payload")))
        put("status", c.getString(c.getColumnIndexOrThrow("status")))
        put("result", c.getString(c.getColumnIndexOrThrow("result")))
        put("created_by", c.getString(c.getColumnIndexOrThrow("created_by")))
        put("created", c.getString(c.getColumnIndexOrThrow("created")))
        put("finished", c.getString(c.getColumnIndexOrThrow("finished")) ?: "")
    }

    fun taskCountsByStatus(): JSONObject {
        val obj = JSONObject()
        readableDatabase.rawQuery("SELECT status, COUNT(*) FROM tasks GROUP BY status", null).use { c ->
            while (c.moveToNext()) obj.put(c.getString(0) ?: "unknown", c.getInt(1))
        }
        return obj
    }

    fun listAlerts(limit: Int = 100): JSONArray {
        val arr = JSONArray()
        readableDatabase.rawQuery("SELECT * FROM alerts ORDER BY id DESC LIMIT ?", arrayOf(limit.toString())).use { c ->
            while (c.moveToNext()) {
                arr.put(JSONObject().apply {
                    put("id", c.getLong(c.getColumnIndexOrThrow("id")))
                    put("room_id", if (c.isNull(c.getColumnIndexOrThrow("room_id"))) JSONObject.NULL else c.getLong(c.getColumnIndexOrThrow("room_id")))
                    put("kind", c.getString(c.getColumnIndexOrThrow("kind")))
                    put("description", c.getString(c.getColumnIndexOrThrow("description")))
                    put("photo", c.getString(c.getColumnIndexOrThrow("photo")))
                    put("status", c.getString(c.getColumnIndexOrThrow("status")))
                    put("created", c.getString(c.getColumnIndexOrThrow("created")))
                    put("resolved_by", c.getString(c.getColumnIndexOrThrow("resolved_by")) ?: "")
                    put("resolved_at", c.getString(c.getColumnIndexOrThrow("resolved_at")) ?: "")
                })
            }
        }
        return arr
    }

    fun addAlert(roomId: Long?, kind: String, description: String, photo: String): Long {
        return writableDatabase.insert("alerts", null, ContentValues().apply {
            if (roomId != null) put("room_id", roomId) else putNull("room_id")
            put("kind", kind)
            put("description", description)
            put("photo", photo)
            put("status", "open")
            put("created", now())
        })
    }

    fun resolveAlert(id: Long, user: String) {
        writableDatabase.update(
            "alerts",
            ContentValues().apply {
                put("status", "resolved")
                put("resolved_by", user)
                put("resolved_at", now())
            },
            "id=?",
            arrayOf(id.toString())
        )
    }

    fun alertCounts(): Pair<Int, Int> {
        var openCount = 0
        var totalCount = 0
        readableDatabase.rawQuery("SELECT COUNT(*) FROM alerts WHERE status='open'", null).use { c ->
            if (c.moveToFirst()) openCount = c.getInt(0)
        }
        readableDatabase.rawQuery("SELECT COUNT(*) FROM alerts", null).use { c ->
            if (c.moveToFirst()) totalCount = c.getInt(0)
        }
        return openCount to totalCount
    }

    fun listRules(): JSONArray {
        val arr = JSONArray()
        readableDatabase.rawQuery("SELECT * FROM rules ORDER BY id DESC LIMIT 20", null).use { c ->
            while (c.moveToNext()) {
                arr.put(JSONObject().apply {
                    put("id", c.getLong(c.getColumnIndexOrThrow("id")))
                    put("household", c.getString(c.getColumnIndexOrThrow("household")))
                    put("examples", c.getString(c.getColumnIndexOrThrow("examples")))
                    put("rules_text", c.getString(c.getColumnIndexOrThrow("rules_text")))
                    put("created", c.getString(c.getColumnIndexOrThrow("created")))
                })
            }
        }
        return arr
    }

    fun saveRuleInduction(household: String, examplesRaw: List<String>, pairs: List<Pair<String, String>>, rulesText: String): Pair<Long, Int> {
        val mapping = JSONObject()
        pairs.forEach { (k, v) -> mapping.put(k, v) }
        val nowTs = now()
        val db = writableDatabase
        val ruleId = db.insert("rules", null, ContentValues().apply {
            put("household", household)
            put("examples", JSONArray(examplesRaw).toString())
            put("rules_text", rulesText)
            put("created", nowTs)
        })
        var maxV = 0
        db.rawQuery("SELECT COALESCE(MAX(version), 0) FROM rule_versions WHERE household=?", arrayOf(household)).use { c ->
            if (c.moveToFirst()) maxV = c.getInt(0)
        }
        db.execSQL("UPDATE rule_versions SET active=0 WHERE household=?", arrayOf(household))
        val newV = maxV + 1
        db.insert("rule_versions", null, ContentValues().apply {
            put("household", household)
            put("version", newV)
            put("mapping_json", mapping.toString())
            put("rules_text", rulesText)
            put("canary_acc", 1.0)
            put("active", 1)
            put("note", "初始归纳（${pairs.size} 条示例）")
            put("created", nowTs)
        })
        return ruleId to newV
    }

    fun getRuleEvolution(household: String): JSONObject {
        val vers = JSONArray()
        var activeObj: JSONObject? = null
        readableDatabase.rawQuery(
            "SELECT * FROM rule_versions WHERE household=? ORDER BY version DESC LIMIT 20",
            arrayOf(household)
        ).use { c ->
            while (c.moveToNext()) {
                val mj = c.getString(c.getColumnIndexOrThrow("mapping_json")) ?: "{}"
                val obj = JSONObject().apply {
                    put("id", c.getLong(c.getColumnIndexOrThrow("id")))
                    put("household", household)
                    put("version", c.getInt(c.getColumnIndexOrThrow("version")))
                    put("mapping_json", mj)
                    put("mapping", try { JSONObject(mj) } catch (_: Exception) { JSONObject() })
                    put("rules_text", c.getString(c.getColumnIndexOrThrow("rules_text")))
                    put("canary_acc", c.getDouble(c.getColumnIndexOrThrow("canary_acc")))
                    put("active", c.getInt(c.getColumnIndexOrThrow("active")))
                    put("note", c.getString(c.getColumnIndexOrThrow("note")))
                    put("created", c.getString(c.getColumnIndexOrThrow("created")))
                }
                if (obj.optInt("active") == 1 && activeObj == null) activeObj = obj
                vers.put(obj)
            }
        }
        val corrs = JSONArray()
        val hardRules = JSONArray()
        readableDatabase.rawQuery(
            "SELECT * FROM rule_corrections WHERE household=? ORDER BY seen_count DESC, id DESC LIMIT 50",
            arrayOf(household)
        ).use { c ->
            while (c.moveToNext()) {
                val seen = c.getInt(c.getColumnIndexOrThrow("seen_count"))
                val promoted = c.getInt(c.getColumnIndexOrThrow("promoted"))
                val obj = JSONObject().apply {
                    put("id", c.getLong(c.getColumnIndexOrThrow("id")))
                    put("household", household)
                    put("item", c.getString(c.getColumnIndexOrThrow("item")))
                    put("predicted_place", c.getString(c.getColumnIndexOrThrow("predicted_place")))
                    put("correct_place", c.getString(c.getColumnIndexOrThrow("correct_place")))
                    put("seen_count", seen)
                    put("promoted", promoted)
                    put("created", c.getString(c.getColumnIndexOrThrow("created")))
                    put("updated", c.getString(c.getColumnIndexOrThrow("updated")))
                }
                corrs.put(obj)
                if (seen >= 3 || promoted == 1) hardRules.put(obj)
            }
        }
        return JSONObject().apply {
            put("household", household)
            put("active_version", activeObj ?: JSONObject.NULL)
            put("versions", vers)
            put("corrections", corrs)
            put("hard_rules", hardRules)
        }
    }

    fun recordRuleCorrection(household: String, item: String, predictedPlace: String, correctPlace: String): JSONObject {
        val db = writableDatabase
        val nowTs = now()
        var cid = -1L
        var seen = 1
        var promoted = 0
        db.rawQuery(
            "SELECT id, seen_count, promoted, predicted_place FROM rule_corrections WHERE household=? AND item=? AND correct_place=?",
            arrayOf(household, item, correctPlace)
        ).use { c ->
            if (c.moveToFirst()) {
                cid = c.getLong(0)
                seen = c.getInt(1) + 1
                promoted = if (c.getInt(2) == 1 || seen >= 3) 1 else 0
                val pred = predictedPlace.ifEmpty { c.getString(3) }
                db.update(
                    "rule_corrections",
                    ContentValues().apply {
                        put("seen_count", seen)
                        put("promoted", promoted)
                        put("predicted_place", pred)
                        put("updated", nowTs)
                    },
                    "id=?",
                    arrayOf(cid.toString())
                )
            }
        }
        if (cid < 0) {
            cid = db.insert("rule_corrections", null, ContentValues().apply {
                put("household", household)
                put("item", item)
                put("predicted_place", predictedPlace)
                put("correct_place", correctPlace)
                put("seen_count", 1)
                put("promoted", 0)
                put("created", nowTs)
                put("updated", nowTs)
            })
        }
        return JSONObject().apply {
            put("ok", true)
            put("id", cid)
            put("household", household)
            put("item", item)
            put("correct_place", correctPlace)
            put("seen_count", seen)
            put("promoted", promoted == 1)
            put("hard_rule_ready", seen >= 3)
        }
    }

    fun evolveRules(household: String, minSeen: Int = 1, force: Boolean = false): JSONObject {
        val evo = getRuleEvolution(household)
        val corrs = evo.getJSONArray("corrections")
        if (corrs.length() == 0) throw IllegalArgumentException("暂无纠偏样本，无法进化")

        val oldMapping = linkedMapOf<String, String>()
        val activeObj = evo.optJSONObject("active_version")
        if (activeObj != null) {
            val mp = activeObj.optJSONObject("mapping")
            if (mp != null) {
                mp.keys().forEach { k -> oldMapping[k] = mp.optString(k) }
            }
        }

        val truth = linkedMapOf<String, String>().apply { putAll(oldMapping) }
        val appliedIds = mutableListOf<Long>()
        val candMapping = linkedMapOf<String, String>().apply { putAll(oldMapping) }

        for (i in 0 until corrs.length()) {
            val c = corrs.getJSONObject(i)
            val item = c.getString("item")
            val place = c.getString("correct_place")
            truth[item] = place
            if (c.getInt("seen_count") >= minSeen || c.getInt("promoted") == 1) {
                candMapping[item] = place
                appliedIds.add(c.getLong("id"))
            }
        }
        if (appliedIds.isEmpty()) throw IllegalArgumentException("没有满足 seen>=$minSeen 的纠偏样本")

        val total = truth.size.coerceAtLeast(1)
        val oldHits = truth.count { (k, v) -> oldMapping[k] == v }
        val newHits = truth.count { (k, v) -> candMapping[k] == v }
        val oldAcc = oldHits.toDouble() / total
        val newAcc = newHits.toDouble() / total
        val canaryPassed = newAcc >= oldAcc - 1e-9
        if (!canaryPassed && !force) {
            throw IllegalStateException("影子金丝雀不通过：候选准确率 ${(newAcc * 100).toInt()}% < 线上 ${(oldAcc * 100).toInt()}%")
        }

        val grouped = candMapping.entries.groupBy({ it.value }, { it.key })
        val rulesText = grouped.entries.joinToString("\n") { (place, items) ->
            "• $place：收纳 ${items.joinToString("、")}"
        }
        val db = writableDatabase
        var maxV = 0
        db.rawQuery("SELECT COALESCE(MAX(version), 0) FROM rule_versions WHERE household=?", arrayOf(household)).use { c ->
            if (c.moveToFirst()) maxV = c.getInt(0)
        }
        val newV = maxV + 1
        val nowTs = now()
        val mappingObj = JSONObject().apply { candMapping.forEach { (k, v) -> put(k, v) } }
        val mappingJson = mappingObj.toString()
        db.execSQL("UPDATE rule_versions SET active=0 WHERE household=?", arrayOf(household))
        val verId = db.insert("rule_versions", null, ContentValues().apply {
            put("household", household)
            put("version", newV)
            put("mapping_json", mappingJson)
            put("rules_text", rulesText)
            put("canary_acc", newAcc)
            put("active", 1)
            put("note", "纠偏进化（应用 ${appliedIds.size} 条，准确率 ${(oldAcc * 100).toInt()}%→${(newAcc * 100).toInt()}%）")
            put("created", nowTs)
        })
        for (id in appliedIds) {
            db.execSQL("UPDATE rule_corrections SET promoted=1 WHERE id=?", arrayOf(id.toString()))
        }
        db.insert("rules", null, ContentValues().apply {
            put("household", household)
            put("examples", JSONArray(candMapping.map { "${it.key}:${it.value}" }).toString())
            put("rules_text", rulesText)
            put("created", nowTs)
        })
        return JSONObject().apply {
            put("ok", true)
            put("version_id", verId)
            put("version", newV)
            put("household", household)
            put("old_acc", oldAcc)
            put("new_acc", newAcc)
            put("old_hits", oldHits)
            put("new_hits", newHits)
            put("total", total)
            put("canary_passed", canaryPassed)
            put("applied_count", appliedIds.size)
            put("mapping", mappingObj)
            put("rules_text", rulesText)
        }
    }

    fun rollbackRule(household: String, versionId: Long): JSONObject {
        val db = writableDatabase
        var targetVer = -1
        db.rawQuery(
            "SELECT version FROM rule_versions WHERE id=? AND household=?",
            arrayOf(versionId.toString(), household)
        ).use { c ->
            if (c.moveToFirst()) targetVer = c.getInt(0)
        }
        if (targetVer < 0) throw IllegalArgumentException("目标规则版本不存在")
        db.execSQL("UPDATE rule_versions SET active=0 WHERE household=?", arrayOf(household))
        db.execSQL("UPDATE rule_versions SET active=1 WHERE id=?", arrayOf(versionId.toString()))
        return JSONObject().apply {
            put("ok", true)
            put("household", household)
            put("active_version_id", versionId)
            put("active_version", targetVer)
        }
    }
}
