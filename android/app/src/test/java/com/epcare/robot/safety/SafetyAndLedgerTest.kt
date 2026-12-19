package com.epcare.robot.safety

import com.epcare.robot.data.LedgerMath
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SafetyAndLedgerTest {

    @Test
    fun safetyVerifier_allowsSafeMove() {
        val res = SafetyVerifier.verify(
            SafetyVerifier.Params(
                dPred = 0.62, speedMs = 0.35, latencyS = 0.25,
                batteryPct = 82.0, estop = false, queueSize = 0, x = 0.3
            ),
            surface = "tile",
            action = "move"
        )
        assertTrue(res.ok)
        assertEquals("SAT", res.status)
        assertTrue(res.unsatCore.isEmpty())
    }

    @Test
    fun safetyVerifier_rejectsNullDistanceAndEstopAndBrakingAndGraspOutOfReach() {
        // M01: null distance -> C0/C1/C2
        val m01 = SafetyVerifier.verify(SafetyVerifier.Params(dPred = null, speedMs = 0.35), action = "move")
        assertFalse(m01.ok)
        assertTrue("C0_RANGING_NON_NULL_GUARD" in m01.unsatCore)

        // M02: short distance high speed -> C1/C2
        val m02 = SafetyVerifier.verify(SafetyVerifier.Params(dPred = 0.20, speedMs = 0.60, latencyS = 0.25), action = "move")
        assertFalse(m02.ok)
        assertTrue("C2_BRAKING_DISTANCE_ENVELOPE" in m02.unsatCore)

        // M04: grab out of reach -> C3
        val m04 = SafetyVerifier.verify(SafetyVerifier.Params(dPred = 0.58, armDxMm = 40.0, duPx = 0.04), action = "grab")
        assertFalse(m04.ok)
        assertTrue("C3_ARM_GRASP_REACH_ENVELOPE" in m04.unsatCore)

        // M07: estop -> C4
        val m07 = SafetyVerifier.verify(SafetyVerifier.Params(dPred = 0.62, estop = true), action = "move")
        assertFalse(m07.ok)
        assertTrue("C4_ESTOP_AND_BATTERY_GUARD" in m07.unsatCore)

        // C5: queue overflow
        val c5 = SafetyVerifier.verify(SafetyVerifier.Params(dPred = 0.62, queueSize = 2), action = "move")
        assertFalse(c5.ok)
        assertTrue("C5_BOUNDED_QUEUE_AND_STEP_CAP" in c5.unsatCore)
    }

    @Test
    fun rangingCalib_matchesLockedMethodBFormula() {
        // Z = 90.1205 / (v - (-12))
        val z = RangingCalib.rowToDistance(138.0)
        assertNotNull(z)
        assertEquals(90.1205 / 150.0, z!!, 1e-4)
    }

    @Test
    fun ledgerMath_projects3dAndChecksFrustumCorrectly() {
        assertEquals("水瓶", LedgerMath.canonicalLabelZh("water bottle"))
        assertEquals("收纳包", LedgerMath.canonicalLabelZh("zipper case"))

        // Robot at (0,0,0), target straight ahead at u=0.5, dist=1.0 -> (1.0, 0.0)
        val (wx, wy) = LedgerMath.projectToWorldXy(
            LedgerMath.WorldObservation(labelZh = "水瓶", distM = 1.0, bboxCenterUNorm = 0.5)
        )
        assertEquals(1.0, wx, 1e-3)
        assertEquals(0.0, wy, 1e-3)

        // In front at 1.0m -> in frustum
        val front = LedgerMath.isInCameraFrustum(1.0, 0.0, 0.0, 0.0, 0.0)
        assertTrue(front.inFrustum)

        // Behind robot at -1.0m -> NOT in frustum (never falsely cleared!)
        val behind = LedgerMath.isInCameraFrustum(-1.0, 0.0, 0.0, 0.0, 0.0)
        assertFalse(behind.inFrustum)
    }
}
