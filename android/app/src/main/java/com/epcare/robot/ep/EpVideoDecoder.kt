package com.epcare.robot.ep

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.ImageFormat
import android.graphics.Paint
import android.graphics.Rect
import android.graphics.YuvImage
import android.media.Image
import android.media.MediaCodec
import android.media.MediaCodecInfo
import android.media.MediaFormat
import java.io.ByteArrayOutputStream
import java.io.InputStream
import java.net.InetSocketAddress
import java.net.Socket
import java.nio.ByteBuffer
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong
import java.util.concurrent.atomic.AtomicReference

/**
 * RoboMaster EP 原始 Annex-B H.264 图传流（TCP 40921）硬件解码器（Android MediaCodec）。
 *
 * 将解码后的 YUV_420_888 帧转换为 JPEG 存入线程安全帧缓冲，
 * 供本地 HTTP /stream.mjpg、/api/control/frame.jpg、抓拍与远程 5070 推理复用。
 * 无真机图传或 replay 模式下自动生成实时遥测画面帧。
 */
class EpVideoDecoder {
    private val latestJpeg = AtomicReference<ByteArray?>(null)
    private val frameCount = AtomicLong(0)
    private val lastFrameTs = AtomicLong(0)
    private val running = AtomicBoolean(false)
    @Volatile
    private var worker: Thread? = null
    @Volatile
    private var activeSocket: Socket? = null

    fun frameCount(): Long = frameCount.get()
    fun lastFrameAgeSec(): Double? {
        val ts = lastFrameTs.get()
        if (ts == 0L) return null
        return ((System.currentTimeMillis() - ts) / 1000.0).coerceAtLeast(0.0)
    }

    fun getLatestJpegOrFallback(
        mode: String,
        connected: Boolean,
        battery: Int?,
        yawDeg: Double,
        posX: Double,
        posY: Double,
        estop: Boolean,
        epIp: String?
    ): ByteArray {
        val live = latestJpeg.get()
        val age = lastFrameAgeSec()
        if (live != null && mode == "real" && age != null && age < 6.0) {
            return live
        }
        return renderSyntheticHudJpeg(mode, connected, battery, yawDeg, posX, posY, estop, epIp)
    }

    fun start(epIp: String, port: Int = EpDiscovery.EP_VIDEO_PORT) {
        stop()
        running.set(true)
        val t = Thread({
            while (running.get()) {
                try {
                    runDecodeLoop(epIp, port)
                } catch (_: Exception) {
                }
                if (running.get()) {
                    try {
                        Thread.sleep(1000)
                    } catch (_: InterruptedException) {
                        break
                    }
                }
            }
        }, "ep-h264-decoder").apply { isDaemon = true }
        worker = t
        t.start()
    }

    fun stop() {
        running.set(false)
        try {
            activeSocket?.close()
        } catch (_: Exception) {
        }
        activeSocket = null
        worker?.interrupt()
        worker = null
    }

    private fun runDecodeLoop(epIp: String, port: Int) {
        val sock = Socket()
        activeSocket = sock
        var codec: MediaCodec? = null
        try {
            sock.connect(InetSocketAddress(epIp, port), 3500)
            sock.soTimeout = 3000
            val input: InputStream = sock.getInputStream()

            val splitter = AnnexBNalSplitter()
            var sps: ByteArray? = null
            var pps: ByteArray? = null
            val readBuf = ByteArray(16384)
            val bufferInfo = MediaCodec.BufferInfo()
            var lastJpegEncodeMs = 0L

            while (running.get()) {
                val n = input.read(readBuf)
                if (n <= 0) break
                val nals = splitter.feed(readBuf, n)
                for (nal in nals) {
                    val nalType = extractNalType(nal)
                    if (nalType == 7) sps = nal
                    if (nalType == 8) pps = nal

                    if (codec == null && sps != null && pps != null) {
                        val fmt = MediaFormat.createVideoFormat(MediaFormat.MIMETYPE_VIDEO_AVC, 1280, 720)
                        fmt.setByteBuffer("csd-0", ByteBuffer.wrap(sps))
                        fmt.setByteBuffer("csd-1", ByteBuffer.wrap(pps))
                        fmt.setInteger(
                            MediaFormat.KEY_COLOR_FORMAT,
                            MediaCodecInfo.CodecCapabilities.COLOR_FormatYUV420Flexible
                        )
                        codec = MediaCodec.createDecoderByType(MediaFormat.MIMETYPE_VIDEO_AVC)
                        codec.configure(fmt, null, null, 0)
                        codec.start()
                    }

                    val activeCodec = codec ?: continue
                    val inIdx = activeCodec.dequeueInputBuffer(15_000)
                    if (inIdx >= 0) {
                        val inBuf = activeCodec.getInputBuffer(inIdx)
                        if (inBuf != null && inBuf.capacity() >= nal.size) {
                            inBuf.clear()
                            inBuf.put(nal)
                            activeCodec.queueInputBuffer(
                                inIdx,
                                0,
                                nal.size,
                                System.nanoTime() / 1000L,
                                0
                            )
                        }
                    }

                    var outIdx = activeCodec.dequeueOutputBuffer(bufferInfo, 0)
                    while (outIdx >= 0) {
                        val nowMs = System.currentTimeMillis()
                        if (nowMs - lastJpegEncodeMs >= 55) { // ~18 FPS cap to keep phone cool
                            val image = activeCodec.getOutputImage(outIdx)
                            if (image != null) {
                                try {
                                    val jpg = yuvImageToJpeg(image, 76)
                                    if (jpg != null) {
                                        latestJpeg.set(jpg)
                                        frameCount.incrementAndGet()
                                        lastFrameTs.set(nowMs)
                                        lastJpegEncodeMs = nowMs
                                    }
                                } finally {
                                    image.close()
                                }
                            }
                        }
                        activeCodec.releaseOutputBuffer(outIdx, false)
                        outIdx = activeCodec.dequeueOutputBuffer(bufferInfo, 0)
                    }
                }
            }
        } finally {
            try {
                codec?.stop()
                codec?.release()
            } catch (_: Exception) {
            }
            try {
                sock.close()
            } catch (_: Exception) {
            }
            if (activeSocket === sock) activeSocket = null
        }
    }

    private fun extractNalType(nal: ByteArray): Int {
        var idx = 0
        if (nal.size >= 4 && nal[0] == 0.toByte() && nal[1] == 0.toByte() &&
            nal[2] == 0.toByte() && nal[3] == 1.toByte()
        ) {
            idx = 4
        } else if (nal.size >= 3 && nal[0] == 0.toByte() && nal[1] == 0.toByte() && nal[2] == 1.toByte()) {
            idx = 3
        }
        return if (idx < nal.size) (nal[idx].toInt() and 0x1F) else -1
    }

    private fun yuvImageToJpeg(image: Image, quality: Int): ByteArray? {
        val w = image.width
        val h = image.height
        val planes = image.planes
        if (planes.size < 3) return null
        val nv21 = ByteArray(w * h * 3 / 2)

        val yBuf = planes[0].buffer
        val yRowStride = planes[0].rowStride
        var dst = 0
        for (row in 0 until h) {
            yBuf.position(row * yRowStride)
            yBuf.get(nv21, dst, w)
            dst += w
        }

        val uBuf = planes[1].buffer
        val vBuf = planes[2].buffer
        val uvRowStride = planes[1].rowStride
        val uvPixelStride = planes[1].pixelStride
        val chromaH = h / 2
        val chromaW = w / 2
        for (row in 0 until chromaH) {
            val rowOffset = row * uvRowStride
            for (col in 0 until chromaW) {
                val idx = rowOffset + col * uvPixelStride
                nv21[dst++] = vBuf.get(idx)
                nv21[dst++] = uBuf.get(idx)
            }
        }

        val out = ByteArrayOutputStream()
        val yuv = YuvImage(nv21, ImageFormat.NV21, w, h, null)
        yuv.compressToJpeg(Rect(0, 0, w, h), quality, out)
        return out.toByteArray()
    }

    companion object {
        fun renderSyntheticHudJpeg(
            mode: String,
            connected: Boolean,
            battery: Int?,
            yawDeg: Double,
            posX: Double,
            posY: Double,
            estop: Boolean,
            epIp: String?
        ): ByteArray {
            val w = 640
            val h = 360
            val bmp = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
            val c = Canvas(bmp)
            c.drawColor(Color.rgb(8, 15, 28))

            val gridPaint = Paint().apply {
                color = Color.argb(48, 59, 130, 246)
                strokeWidth = 1f
            }
            for (x in 0..w step 40) c.drawLine(x.toFloat(), 0f, x.toFloat(), h.toFloat(), gridPaint)
            for (y in 0..h step 40) c.drawLine(0f, y.toFloat(), w.toFloat(), y.toFloat(), gridPaint)

            // Horizon & ground calibration guide
            val horPaint = Paint().apply {
                color = Color.argb(120, 16, 185, 129)
                strokeWidth = 2f
            }
            c.drawLine(0f, 180f, w.toFloat(), 180f, horPaint)
            c.drawLine(w / 2f, 120f, w / 2f, 240f, horPaint)

            val titlePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                color = if (estop) Color.rgb(248, 113, 113) else Color.rgb(235, 241, 252)
                textSize = 22f
                isFakeBoldText = true
            }
            val subPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                color = Color.rgb(142, 164, 200)
                textSize = 15f
            }
            val statusLine = when {
                estop -> "⛔ E-STOP ACTIVE — ALL MOTION LOCKED"
                connected && mode == "real" -> "EP REAL STREAM CONNECTING (${epIp ?: "TCP:40921"})"
                connected && mode == "replay" -> "EPCare Android · REPLAY / STANDALONE SIM"
                else -> "EP DISCONNECTED — OPEN 「设备与安全」 OR 「📡配网」"
            }
            c.drawText(statusLine, 24f, 44f, titlePaint)
            c.drawText(
                String.format(
                    "ODOM: x=%.2fm  y=%.2fm  yaw=%.1f°   BAT: %s",
                    posX, posY, yawDeg, if (battery != null) "$battery%" else "—"
                ),
                24f, 76f, subPaint
            )
            c.drawText("Android Direct Hotspot Mode · TCP 40923 / UDP 40924 / H.264 40921", 24f, 336f, subPaint)

            val out = ByteArrayOutputStream()
            bmp.compress(Bitmap.CompressFormat.JPEG, 78, out)
            bmp.recycle()
            return out.toByteArray()
        }
    }
}

/**
 * 纯 Kotlin Annex-B H.264 字节流拆包器（便于 JVM 单元测试验证）。
 */
class AnnexBNalSplitter {
    private val acc = ByteArrayOutputStream()

    fun feed(chunk: ByteArray, length: Int = chunk.size): List<ByteArray> {
        if (length <= 0) return emptyList()
        acc.write(chunk, 0, length)
        val data = acc.toByteArray()
        val starts = mutableListOf<Int>()
        var i = 0
        while (i + 3 < data.size) {
            if (data[i] == 0.toByte() && data[i + 1] == 0.toByte()) {
                if (data[i + 2] == 1.toByte()) {
                    starts.add(i)
                    i += 3
                    continue
                } else if (i + 3 < data.size && data[i + 2] == 0.toByte() && data[i + 3] == 1.toByte()) {
                    starts.add(i)
                    i += 4
                    continue
                }
            }
            i++
        }
        if (starts.size < 2) {
            // Prevent unbounded growth if garbage arrives
            if (data.size > 512 * 1024) acc.reset()
            return emptyList()
        }
        val complete = mutableListOf<ByteArray>()
        for (idx in 0 until starts.size - 1) {
            val from = starts[idx]
            val to = starts[idx + 1]
            if (to > from) {
                complete.add(data.copyOfRange(from, to))
            }
        }
        val tailStart = starts.last()
        acc.reset()
        acc.write(data, tailStart, data.size - tailStart)
        return complete
    }
}
