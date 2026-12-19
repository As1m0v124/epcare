package com.epcare.robot.safety

import org.json.JSONArray
import org.json.JSONObject
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.round

/**
 * 共享测距标定数学（与 backend/ranging_calib.py 及 calibration_lock.json 严格一致）：
 * - Method B: Z = a_B / (v - y_h)
 * - Method C: 1/Z = a_C * disp + b_C
 * - Safe lower bound: Z_hat - k * sigma(surface)
 */
object RangingCalib {
    data class LockConfig(
        val version: String = "v1-9pt",
        val methodBA: Double = 90.1205,
        val methodBYh: Double = -12.0,
        val methodBAbsRel: Double = 0.0304,
        val methodCA: Double = 0.84908,
        val methodCB: Double = 0.032706,
        val methodCAbsRel: Double = 0.0321,
        val alphaFuse: Double = 1.0,
        val datasetFiles: Int = 9,
        val datasetPoints: Int = 9
    ) {
        fun toJson(): JSONObject = JSONObject().apply {
            put("version", version)
            put("method_b", JSONObject().put("a", methodBA).put("y_h", methodBYh).put("absrel", methodBAbsRel))
            put("method_c", JSONObject().put("a", methodCA).put("b", methodCB).put("absrel", methodCAbsRel))
            put("alpha_fuse", alphaFuse)
            put("dataset", JSONObject().put("files", datasetFiles).put("points", datasetPoints))
        }
    }

    val SURFACE_SIGMA = mapOf("tile" to 0.035, "wood" to 0.045, "carpet" to 0.060)

    fun rowToDistance(vPx: Double, lock: LockConfig = LockConfig()): Double? {
        val den = vPx - lock.methodBYh
        if (den <= 1.0) return null
        val z = lock.methodBA / den
        return if (z > 0.05 && z < 20.0) z else null
    }

    fun depthToDistance(disp: Double, lock: LockConfig = LockConfig()): Double? {
        val inv = lock.methodCA * disp + lock.methodCB
        if (inv <= 1e-4) return null
        val z = 1.0 / inv
        return if (z > 0.05 && z < 20.0) z else null
    }

    fun safeDistance(zHat: Double?, surface: String = "tile", k: Double = 2.0): Double? {
        if (zHat == null) return null
        val sigma = SURFACE_SIGMA[surface] ?: 0.05
        return max(0.0, zHat - k * sigma)
    }
}

/**
 * EP 动作前 C0–C5 安全契约校验器（与 backend/z3_ep_safety_verifier.py 100% 数值等价）。
 *
 * 契约：
 *   C0 测距非空下界     : d_pred != null && d_pred > 0
 *   C1 测距置信下界     : d_pred - k*sigma(surface) >= 0.22
 *   C2 制动距离包络     : v*tau + v^2/(2*mu*g) <= (d_pred - k*sigma) - 0.05
 *   C3 机械臂抓取包络   : 0.18 <= d_pred <= 0.35 && |du| <= 0.12 && |dx_arm| <= 60mm
 *   C4 急停与电量       : !estop && battery >= 15
 *   C5 队列与步长       : queue_size < 2 && |x| <= 1.0 && |y| <= 1.0
 */
object SafetyVerifier {
    const val G = 9.81
    val MU = mapOf("tile" to 0.45, "wood" to 0.55, "carpet" to 0.70)
    val SIGMA = mapOf("tile" to 0.035, "wood" to 0.045, "carpet" to 0.060)
    const val D_MIN_CLEARANCE = 0.22
    const val D_TARGET_STOP = 0.05
    const val ARM_RANGE_MIN = 0.18
    const val ARM_RANGE_MAX = 0.35
    const val ARM_DU_MAX = 0.12
    const val ARM_DX_MAX = 60.0
    const val BATTERY_MIN = 15.0
    const val QUEUE_MAX = 2
    const val STEP_MAX = 1.0

    data class Params(
        val dPred: Double? = null,
        val speedMs: Double = 0.0,
        val latencyS: Double = 0.0,
        val armDxMm: Double = 0.0,
        val duPx: Double = 0.0,
        val batteryPct: Double = 100.0,
        val estop: Boolean = false,
        val queueSize: Int = 0,
        val x: Double = 0.0,
        val y: Double = 0.0
    )

    data class VerifyResult(
        val status: String,
        val ok: Boolean,
        val unsatCore: List<String>,
        val brakingDistM: Double,
        val safeDistLowerM: Double?,
        val backend: String,
        val surface: String
    ) {
        fun toJson(): JSONObject = JSONObject().apply {
            put("status", status)
            put("ok", ok)
            put("unsat_core", JSONArray(unsatCore))
            put("computed", JSONObject().apply {
                put("braking_dist_m", brakingDistM)
                put("safe_dist_lower_m", safeDistLowerM ?: JSONObject.NULL)
            })
            put("backend", backend)
            put("surface", surface)
        }
    }

    fun verify(
        params: Params,
        surface: String = "tile",
        k: Double = 2.0,
        action: String = "move"
    ): VerifyResult {
        val surf = if (surface in MU) surface else "tile"
        val mu = MU[surf]!!
        val sigma = SIGMA[surf]!!

        val brake = params.speedMs * params.latencyS + (params.speedMs * params.speedMs) / (2.0 * mu * G)
        val safe = params.dPred?.let { it - k * sigma }

        val checks = linkedMapOf<String, Boolean>()
        checks["C4_ESTOP_AND_BATTERY_GUARD"] = (!params.estop) && (params.batteryPct >= BATTERY_MIN)
        checks["C5_BOUNDED_QUEUE_AND_STEP_CAP"] =
            (params.queueSize < QUEUE_MAX) && (abs(params.x) <= STEP_MAX) && (abs(params.y) <= STEP_MAX)

        when (action.lowercase()) {
            "move" -> {
                checks["C0_RANGING_NON_NULL_GUARD"] = (params.dPred != null && params.dPred > 0.0)
                checks["C1_RANGING_CONFIDENCE_BOUND"] = (safe != null && safe >= D_MIN_CLEARANCE)
                checks["C2_BRAKING_DISTANCE_ENVELOPE"] = (safe != null && brake <= safe - D_TARGET_STOP)
            }
            "grab" -> {
                checks["C0_RANGING_NON_NULL_GUARD"] = (params.dPred != null && params.dPred > 0.0)
                checks["C3_ARM_GRASP_REACH_ENVELOPE"] = (
                    params.dPred != null &&
                        params.dPred in ARM_RANGE_MIN..ARM_RANGE_MAX &&
                        abs(params.duPx) <= ARM_DU_MAX &&
                        abs(params.armDxMm) <= ARM_DX_MAX
                    )
            }
        }

        val violated = checks.filterValues { !it }.keys.sorted()
        val ok = violated.isEmpty()
        return VerifyResult(
            status = if (ok) "SAT" else "UNSAT",
            ok = ok,
            unsatCore = violated,
            brakingDistM = round(brake * 1000.0) / 1000.0,
            safeDistLowerM = safe?.let { round(it * 1000.0) / 1000.0 },
            backend = "exact-kotlin",
            surface = surf
        )
    }
}
