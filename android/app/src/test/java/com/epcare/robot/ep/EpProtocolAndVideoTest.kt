package com.epcare.robot.ep

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test

class EpProtocolAndVideoTest {

    @Test
    fun plaintextFormatting_convertsArmMmToCmAndScalesGripperForce() {
        assertEquals("chassis speed x 0.350 y -0.100 z 30.00;", EpPlaintextProtocol.fmtChassisSpeed(0.35, -0.1, 30.0))
        assertEquals("robotic_arm move x 4.50 y -3.50;", EpPlaintextProtocol.fmtArmMoveMm(45, -35))
        assertEquals(1, EpPlaintextProtocol.powerToGripperLevel(10))
        assertEquals(2, EpPlaintextProtocol.powerToGripperLevel(50))
        assertEquals(4, EpPlaintextProtocol.powerToGripperLevel(80))
        assertEquals("robotic_gripper open 4;", EpPlaintextProtocol.fmtGripper("open", 80))
        assertEquals("robotic_gripper close 2;", EpPlaintextProtocol.fmtGripper("close", 40))
    }

    @Test
    fun parseChassisPush_extractsPositionAndAttitude() {
        val line = "chassis push position 0.52 -0.14 0.00 attitude 1.2 -0.5 45.6;"
        val parsed = EpPlaintextProtocol.parseChassisPush(line)
        assertNotNull(parsed)
        assertEquals(0.52, parsed!!.x!!, 1e-4)
        assertEquals(-0.14, parsed.y!!, 1e-4)
        assertEquals(45.6, parsed.yaw!!, 1e-4)
    }

    @Test
    fun parseRobotIpBroadcast_extractsIpv4() {
        assertEquals("192.168.43.102", EpDiscovery.parseRobotIpBroadcast("robot ip 192.168.43.102"))
        assertNull(EpDiscovery.parseRobotIpBroadcast("invalid packet"))
    }

    @Test
    fun annexBNalSplitter_splitsAcrossChunks() {
        val splitter = AnnexBNalSplitter()
        val nal1 = byteArrayOf(0, 0, 0, 1, 0x67, 0x42, 0x00)
        val nal2 = byteArrayOf(0, 0, 0, 1, 0x68, 0xCE.toByte())
        val nal3 = byteArrayOf(0, 0, 1, 0x65, 0x88.toByte(), 0x11)
        val stream = nal1 + nal2 + nal3

        val out1 = splitter.feed(stream.copyOfRange(0, 5))
        assertEquals(0, out1.size)
        val out2 = splitter.feed(stream.copyOfRange(5, stream.size))
        assertEquals(2, out2.size)
        assertEquals(0x67, out2[0][4].toInt() and 0xFF)
        assertEquals(0x68, out2[1][4].toInt() and 0xFF)
    }
}
