package com.epcare.robot.ep

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.nio.charset.StandardCharsets

class EpQrCodecTest {

    @Test
    fun buildQrPayload_matchesOfficialDjiRobomasterSdkGoldenVector() {
        // Golden vector verified directly against ep38 robomaster.conn.ConnectionHelper:
        // h = ConnectionHelper(); h._appid = '12345'; h.build_qrcode_string('MyPhoneAP', '88888888')
        val actual = EpQrCodec.buildQrPayload(
            ssid = "MyPhoneAP",
            password = "88888888",
            appId = "12345",
            countryCode = "CN"
        )
        assertEquals("Dr5A+FDsWMZ/NMps1mn1dvhC5HujcMWON5whqhM=", actual)
    }

    @Test
    fun simpleEncrypt_isSelfInverse() {
        val plain = "HelloRoboMasterEP12345".toByteArray(StandardCharsets.UTF_8)
        val enc = EpQrCodec.simpleEncrypt(plain)
        val dec = EpQrCodec.simpleEncrypt(enc)
        assertEquals(String(plain, StandardCharsets.UTF_8), String(dec, StandardCharsets.UTF_8))
    }

    @Test
    fun unpackPairingPacket_parsesIpMacAndAppId() {
        val raw = ByteArray(24)
        raw[0] = 0x5A
        raw[1] = 0x5B
        raw[5] = 0x01 // pairing=1
        raw[6] = 192.toByte()
        raw[7] = 168.toByte()
        raw[8] = 43.toByte()
        raw[9] = 88.toByte()
        raw[10] = 0xAA.toByte(); raw[11] = 0xBB.toByte(); raw[12] = 0xCC.toByte()
        raw[13] = 0x01; raw[14] = 0x02; raw[15] = 0x03
        val app = "15678".toByteArray(StandardCharsets.UTF_8)
        System.arraycopy(app, 0, raw, 16, app.size)

        val encrypted = EpQrCodec.simpleEncrypt(raw)
        val parsed = EpQrCodec.unpackPairingPacket(encrypted)
        assertNotNull(parsed)
        assertTrue(parsed!!.isPairing)
        assertEquals("192.168.43.88", parsed.ip)
        assertEquals("aa:bb:cc:01:02:03", parsed.mac)
        assertEquals("15678", parsed.recvAppId)
    }

    @Test
    fun unpackPairingPacket_rejectsInvalidSof() {
        val garbage = EpQrCodec.simpleEncrypt(ByteArray(24) { 0x11 })
        assertNull(EpQrCodec.unpackPairingPacket(garbage))
    }
}
