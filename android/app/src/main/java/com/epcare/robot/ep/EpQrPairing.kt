package com.epcare.robot.ep

import android.graphics.Bitmap
import android.graphics.Color
import com.google.zxing.BarcodeFormat
import com.google.zxing.EncodeHintType
import com.google.zxing.qrcode.QRCodeWriter
import java.io.ByteArrayOutputStream
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.Inet4Address
import java.net.NetworkInterface
import java.net.SocketTimeoutException
import java.nio.charset.StandardCharsets
import java.util.Base64
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference
import kotlin.random.Random

/**
 * DJI RoboMaster EP STA Wi-Fi 配网二维码编码与 UDP 45678 握手监听。
 *
 * 严格对齐官方 robomaster-sdk (conn.py / protocol.py / algo.py):
 * - STAConnInfo.pack():
 *   [0] = (ssidLen & 0x3F) | ((pwdLen & 0x03) << 6)
 *   [1] = (pwdLen >>> 2) | (hasBssid << 3)
 *   [2..9] = 8-byte null-padded appid
 *   [10..11] = 2-byte country code ("CN")
 *   [12..12+ssidLen-1] = ssid UTF-8
 *   [12+ssidLen..12+ssidLen+pwdLen-1] = password UTF-8
 * - algo.simple_encrypt(): XOR stream starting at key=0x07, key=(key+7)^178
 * - Base64 编码后生成二维码供 EP 摄像头扫码连入手机热点。
 * - UDP 45678 接收加密配网包 (SOF=0x5a5b)，校验 appid 一致后回发 appid 完成握手并返回小车 IP。
 */
object EpQrCodec {

    const val PAIRING_UDP_PORT = 45678

    fun simpleEncrypt(data: ByteArray): ByteArray {
        val buf = ByteArray(data.size)
        var key = 0x07
        for (i in data.indices) {
            val b = data[i].toInt() and 0xFF
            buf[i] = (b xor key).toByte()
            key = ((key + 7) xor 178) and 0xFF
        }
        return buf
    }

    fun packStaConnInfo(
        ssid: String,
        password: String,
        appId: String,
        countryCode: String = "CN"
    ): ByteArray {
        val ssidBytes = ssid.toByteArray(StandardCharsets.UTF_8)
        val pwdBytes = password.toByteArray(StandardCharsets.UTF_8)
        val appBytes = appId.toByteArray(StandardCharsets.UTF_8)
        val ccBytes = countryCode.take(2).padEnd(2, ' ').toByteArray(StandardCharsets.UTF_8)

        require(ssidBytes.size in 1..63) { "热点名称长度必须在 1-63 字节之间" }
        require(pwdBytes.size <= 63) { "热点密码长度不能超过 63 字节" }

        val buf = ByteArray(12 + ssidBytes.size + pwdBytes.size)
        buf[0] = ((ssidBytes.size and 0x3F) or ((pwdBytes.size and 0x03) shl 6)).toByte()
        buf[1] = ((pwdBytes.size ushr 2) and 0xFF).toByte()
        val copyAppLen = minOf(8, appBytes.size)
        System.arraycopy(appBytes, 0, buf, 2, copyAppLen)
        System.arraycopy(ccBytes, 0, buf, 10, 2)
        System.arraycopy(ssidBytes, 0, buf, 12, ssidBytes.size)
        System.arraycopy(pwdBytes, 0, buf, 12 + ssidBytes.size, pwdBytes.size)
        return buf
    }

    fun buildQrPayload(
        ssid: String,
        password: String,
        appId: String,
        countryCode: String = "CN"
    ): String {
        val packed = packStaConnInfo(ssid, password, appId, countryCode)
        val encrypted = simpleEncrypt(packed)
        return Base64.getEncoder().encodeToString(encrypted)
    }

    data class PairingPacket(
        val isPairing: Boolean,
        val ip: String,
        val mac: String,
        val recvAppId: String
    )

    fun unpackPairingPacket(encryptedData: ByteArray): PairingPacket? {
        if (encryptedData.size < 23) return null
        val buf = simpleEncrypt(encryptedData)
        val sof = ((buf[0].toInt() and 0xFF) shl 8) or (buf[1].toInt() and 0xFF)
        if (sof != 0x5A5B) return null
        val isPairing = (buf[5].toInt() and 0x01) == 1
        val ip = "${buf[6].toInt() and 0xFF}.${buf[7].toInt() and 0xFF}." +
            "${buf[8].toInt() and 0xFF}.${buf[9].toInt() and 0xFF}"
        val mac = (10..15).joinToString(":") {
            String.format("%02x", buf[it].toInt() and 0xFF)
        }
        val recvAppId = String(buf, 16, minOf(7, buf.size - 16), StandardCharsets.UTF_8)
            .replace("\u0000", "")
            .trim()
        return PairingPacket(isPairing, ip, mac, recvAppId)
    }
}

data class NetworkInterfaceInfo(
    val name: String,
    val ip: String,
    val isLikelyHotspot: Boolean
)

data class PairingSessionStatus(
    val active: Boolean = false,
    val state: String = "idle", // idle | waiting | paired | timeout | error
    val ssid: String = "",
    val appId: String = "",
    val qrPayload: String = "",
    val robotIp: String? = null,
    val robotMac: String? = null,
    val message: String = "未开始配网"
)

class EpQrPairingManager {
    private val statusRef = AtomicReference(PairingSessionStatus())
    private val running = AtomicBoolean(false)
    @Volatile
    private var listenerThread: Thread? = null
    @Volatile
    private var activeSocket: DatagramSocket? = null

    fun status(): PairingSessionStatus = statusRef.get()

    fun startPairing(ssid: String, password: String, countryCode: String = "CN"): PairingSessionStatus {
        stopPairing()
        val appId = Random.nextInt(10000, 20000).toString()
        val payload = EpQrCodec.buildQrPayload(ssid.trim(), password, appId, countryCode)
        val initStatus = PairingSessionStatus(
            active = true,
            state = "waiting",
            ssid = ssid.trim(),
            appId = appId,
            qrPayload = payload,
            message = "请将 EP 拨至「组网模式」，开机后按配网键，将手机二维码对准机器人摄像头 15-30cm"
        )
        statusRef.set(initStatus)
        running.set(true)

        val t = Thread({
            var sock: DatagramSocket? = null
            try {
                sock = DatagramSocket(EpQrCodec.PAIRING_UDP_PORT).apply {
                    reuseAddress = true
                    broadcast = true
                    soTimeout = 1000
                }
                activeSocket = sock
                val buf = ByteArray(1024)
                val deadline = System.currentTimeMillis() + 180_000L
                while (running.get() && System.currentTimeMillis() < deadline) {
                    val pkt = DatagramPacket(buf, buf.size)
                    try {
                        sock.receive(pkt)
                    } catch (_: SocketTimeoutException) {
                        continue
                    }
                    val raw = buf.copyOf(pkt.length)
                    val parsed = EpQrCodec.unpackPairingPacket(raw)
                    if (parsed != null && parsed.recvAppId == appId) {
                        val replyBytes = appId.toByteArray(StandardCharsets.UTF_8)
                        val reply = DatagramPacket(replyBytes, replyBytes.size, pkt.address, pkt.port)
                        try {
                            sock.send(reply)
                            sock.send(reply)
                        } catch (_: Exception) {
                        }
                        val resolvedIp = if (parsed.ip == "0.0.0.0") pkt.address.hostAddress ?: parsed.ip else parsed.ip
                        statusRef.set(
                            initStatus.copy(
                                active = false,
                                state = "paired",
                                robotIp = resolvedIp,
                                robotMac = parsed.mac,
                                message = "配网握手成功！小车已连入手机热点，IP=$resolvedIp（MAC ${parsed.mac}）"
                            )
                        )
                        running.set(false)
                        return@Thread
                    }
                }
                if (running.get()) {
                    statusRef.set(
                        initStatus.copy(
                            active = false,
                            state = "timeout",
                            message = "等待配网超时（180s），可重新生成或直接点击「扫描热点内小车」"
                        )
                    )
                }
            } catch (e: Exception) {
                if (running.get()) {
                    statusRef.set(
                        initStatus.copy(
                            active = false,
                            state = "error",
                            message = "UDP 45678 监听异常：${e.message}（若小车已连热点，可直接点击扫描连接）"
                        )
                    )
                }
            } finally {
                running.set(false)
                try {
                    sock?.close()
                } catch (_: Exception) {
                }
                if (activeSocket === sock) activeSocket = null
            }
        }, "ep-qr-pairing").apply { isDaemon = true }
        listenerThread = t
        t.start()
        return initStatus
    }

    fun stopPairing() {
        running.set(false)
        try {
            activeSocket?.close()
        } catch (_: Exception) {
        }
        activeSocket = null
    }

    fun renderCurrentQrPng(sizePx: Int = 520): ByteArray? {
        val payload = statusRef.get().qrPayload
        if (payload.isEmpty()) return null
        return renderQrPng(payload, sizePx)
    }

    companion object {
        fun renderQrPng(content: String, sizePx: Int = 520): ByteArray {
            val hints = mapOf(
                EncodeHintType.MARGIN to 2,
                EncodeHintType.CHARACTER_SET to "UTF-8"
            )
            val matrix = QRCodeWriter().encode(content, BarcodeFormat.QR_CODE, sizePx, sizePx, hints)
            val bmp = Bitmap.createBitmap(sizePx, sizePx, Bitmap.Config.ARGB_8888)
            val pixels = IntArray(sizePx * sizePx)
            for (y in 0 until sizePx) {
                val offset = y * sizePx
                for (x in 0 until sizePx) {
                    pixels[offset + x] = if (matrix.get(x, y)) Color.BLACK else Color.WHITE
                }
            }
            bmp.setPixels(pixels, 0, sizePx, 0, 0, sizePx, sizePx)
            val out = ByteArrayOutputStream()
            bmp.compress(Bitmap.CompressFormat.PNG, 100, out)
            bmp.recycle()
            return out.toByteArray()
        }

        fun listLocalIpv4Interfaces(): List<NetworkInterfaceInfo> {
            val result = mutableListOf<NetworkInterfaceInfo>()
            try {
                val ifaces = NetworkInterface.getNetworkInterfaces() ?: return emptyList()
                while (ifaces.hasMoreElements()) {
                    val ni = ifaces.nextElement()
                    if (!ni.isUp || ni.isLoopback) continue
                    val name = ni.name.lowercase()
                    val addrs = ni.inetAddresses
                    while (addrs.hasMoreElements()) {
                        val addr = addrs.nextElement()
                        if (addr is Inet4Address && !addr.isLoopbackAddress) {
                            val ip = addr.hostAddress ?: continue
                            val hotspotLikely = name.contains("ap") || name.contains("swlan") ||
                                name.contains("softap") || name.contains("wlan1") ||
                                name.contains("wlan2") || name.contains("rndis") ||
                                ip.startsWith("192.168.43.") || ip.startsWith("192.168.137.") ||
                                ip.startsWith("172.20.10.")
                            result.add(NetworkInterfaceInfo(ni.name, ip, hotspotLikely))
                        }
                    }
                }
            } catch (_: Exception) {
            }
            return result.sortedByDescending { it.isLikelyHotspot }
        }
    }
}
