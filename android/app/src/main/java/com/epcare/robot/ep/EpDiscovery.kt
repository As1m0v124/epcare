package com.epcare.robot.ep

import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetSocketAddress
import java.net.Socket
import java.net.SocketTimeoutException
import java.nio.charset.StandardCharsets
import java.util.concurrent.Callable
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

data class DiscoveredRobot(
    val ip: String,
    val source: String,
    val sn: String? = null,
    val sdkOk: Boolean = false
)

/**
 * 零配置发现 RoboMaster EP：
 * 1. UDP 40926 监听明文 SDK IP 广播 ("robot ip <IP>")；
 * 2. 并行探测手机热点/Wi-Fi 网段 (/24) 的 TCP 40923 明文控制端口 + AP 默认 192.168.2.1。
 */
object EpDiscovery {
    const val EP_CTRL_PORT = 40923
    const val EP_PUSH_PORT = 40924
    const val EP_IP_BROADCAST_PORT = 40926
    const val EP_VIDEO_PORT = 40921
    const val EP_AP_DEFAULT_IP = "192.168.2.1"

    fun parseRobotIpBroadcast(payload: String): String? {
        val m = Regex("""robot\s+ip\s+(\d{1,3}(?:\.\d{1,3}){3})""", RegexOption.IGNORE_CASE)
            .find(payload.trim())
        return m?.groupValues?.getOrNull(1)
    }

    fun probePlaintextSdk(ip: String, timeoutMs: Int = 350): Boolean {
        return try {
            Socket().use { s ->
                s.connect(InetSocketAddress(ip, EP_CTRL_PORT), timeoutMs)
                s.soTimeout = timeoutMs
                val out = s.getOutputStream()
                out.write("command;".toByteArray(StandardCharsets.US_ASCII))
                out.flush()
                val buf = ByteArray(128)
                val n = s.getInputStream().read(buf)
                val resp = if (n > 0) String(buf, 0, n, StandardCharsets.US_ASCII).trim() else ""
                resp.contains("ok", ignoreCase = true) || resp.isNotEmpty()
            }
        } catch (_: Exception) {
            false
        }
    }

    fun listenBroadcast40926(timeoutMs: Int = 1800): List<DiscoveredRobot> {
        val found = linkedMapOf<String, DiscoveredRobot>()
        var sock: DatagramSocket? = null
        try {
            sock = DatagramSocket(EP_IP_BROADCAST_PORT).apply {
                reuseAddress = true
                broadcast = true
                soTimeout = 300
            }
            val buf = ByteArray(512)
            val deadline = System.currentTimeMillis() + timeoutMs
            while (System.currentTimeMillis() < deadline) {
                val pkt = DatagramPacket(buf, buf.size)
                try {
                    sock.receive(pkt)
                } catch (_: SocketTimeoutException) {
                    continue
                }
                val text = String(buf, 0, pkt.length, StandardCharsets.UTF_8)
                val ip = parseRobotIpBroadcast(text) ?: pkt.address.hostAddress
                if (!ip.isNullOrBlank() && ip !in found) {
                    found[ip] = DiscoveredRobot(ip = ip, source = "udp_40926", sdkOk = true)
                }
            }
        } catch (_: Exception) {
        } finally {
            try {
                sock?.close()
            } catch (_: Exception) {
            }
        }
        return found.values.toList()
    }

    fun discoverRobots(extraHints: List<String> = emptyList(), scanSubnet: Boolean = true): List<DiscoveredRobot> {
        val found = linkedMapOf<String, DiscoveredRobot>()

        // 1) Quick UDP 40926 broadcast listen
        for (r in listenBroadcast40926(1200)) {
            found[r.ip] = r
        }

        // 2) Candidate IPs (hints + AP default + active hotspot/Wi-Fi subnets)
        val candidates = linkedSetOf<String>()
        extraHints.filter { it.isNotBlank() }.forEach { candidates.add(it.trim()) }
        candidates.add(EP_AP_DEFAULT_IP)

        if (scanSubnet) {
            val ifaces = EpQrPairingManager.listLocalIpv4Interfaces()
            // Prioritize hotspot subnets first, cap to 2 subnets to keep scan ~1.5s
            val prefixes = ifaces.mapNotNull { info ->
                val parts = info.ip.split(".")
                if (parts.size == 4) "${parts[0]}.${parts[1]}.${parts[2]}" to info.ip else null
            }.distinctBy { it.first }.take(2)

            for ((prefix, selfIp) in prefixes) {
                for (host in 1..254) {
                    val ip = "$prefix.$host"
                    if (ip != selfIp) candidates.add(ip)
                }
            }
        }

        val toScan = candidates.filter { it !in found }
        if (toScan.isNotEmpty()) {
            val pool = Executors.newFixedThreadPool(36)
            try {
                val tasks = toScan.map { ip ->
                    Callable {
                        if (probePlaintextSdk(ip, timeoutMs = 260)) {
                            DiscoveredRobot(
                                ip = ip,
                                source = if (ip == EP_AP_DEFAULT_IP) "ap_direct" else "tcp_40923_scan",
                                sdkOk = true
                            )
                        } else {
                            null
                        }
                    }
                }
                val futures = pool.invokeAll(tasks, 4, TimeUnit.SECONDS)
                for (f in futures) {
                    if (f.isDone && !f.isCancelled) {
                        val item = try { f.get() } catch (_: Exception) { null }
                        if (item != null && item.ip !in found) {
                            found[item.ip] = item
                        }
                    }
                }
            } catch (_: Exception) {
            } finally {
                pool.shutdownNow()
            }
        }

        return found.values.toList()
    }
}
