package com.epcare.robot.service

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.wifi.WifiManager
import android.os.Binder
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import com.epcare.robot.data.AppConfig
import com.epcare.robot.data.LocalDb
import com.epcare.robot.data.ObjectLedger
import com.epcare.robot.ep.EpQrPairingManager
import com.epcare.robot.ep.EpRobotDriver
import com.epcare.robot.server.LocalApiServer
import com.epcare.robot.ui.MainActivity
import com.epcare.robot.update.UpdateManager
import fi.iki.elonen.NanoHTTPD

/**
 * 前台常驻服务：持有 RoboMaster EP 直连驱动、本地 SQLite/LEDGER、热点配网与 127.0.0.1:18000 内嵌 HTTP 服务。
 * 持有 MulticastLock 保障手机热点/局域网 UDP 40924/40926/45678 广播收包稳定。
 */
class EpCareService : Service() {

    companion object {
        const val CHANNEL_ID = "epcare_robot_service"
        const val NOTIF_ID = 18000
        const val LOCAL_PORT = 18000
    }

    inner class LocalBinder : Binder() {
        fun getService(): EpCareService = this@EpCareService
    }

    private val binder = LocalBinder()

    lateinit var config: AppConfig
        private set
    lateinit var db: LocalDb
        private set
    lateinit var ledger: ObjectLedger
        private set
    lateinit var driver: EpRobotDriver
        private set
    lateinit var pairing: EpQrPairingManager
        private set
    lateinit var updater: UpdateManager
        private set
    lateinit var server: LocalApiServer
        private set

    private var multicastLock: WifiManager.MulticastLock? = null
    @Volatile
    var uiListener: ((String, String) -> Unit)? = null

    override fun onCreate() {
        super.onCreate()
        createNotificationChannel()
        ServiceCompat.startForeground(
            this,
            NOTIF_ID,
            buildNotification("本地控制中枢运行中 · 127.0.0.1:$LOCAL_PORT"),
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC else 0
        )

        try {
            val wm = applicationContext.getSystemService(Context.WIFI_SERVICE) as? WifiManager
            multicastLock = wm?.createMulticastLock("epcare_udp_lock")?.apply {
                setReferenceCounted(false)
                acquire()
            }
        } catch (_: Exception) {
        }

        config = AppConfig(applicationContext)
        db = LocalDb(applicationContext)
        ledger = ObjectLedger(db)
        driver = EpRobotDriver()
        pairing = EpQrPairingManager()
        updater = UpdateManager(applicationContext, config)
        server = LocalApiServer(
            context = applicationContext,
            driver = driver,
            db = db,
            ledger = ledger,
            config = config,
            pairing = pairing,
            updater = updater,
            onUiCallback = { ev, payload -> uiListener?.invoke(ev, payload) },
            port = LOCAL_PORT
        )
        try {
            server.start(NanoHTTPD.SOCKET_READ_TIMEOUT, false)
        } catch (_: Exception) {
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        return START_STICKY
    }

    override fun onBind(intent: Intent?): IBinder = binder

    override fun onDestroy() {
        uiListener = null
        try { server.stop() } catch (_: Exception) {}
        try { pairing.stopPairing() } catch (_: Exception) {}
        try { driver.shutdown() } catch (_: Exception) {}
        try { db.close() } catch (_: Exception) {}
        try { multicastLock?.takeIf { it.isHeld }?.release() } catch (_: Exception) {}
        super.onDestroy()
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val ch = NotificationChannel(
                CHANNEL_ID,
                "EPCare 机器人直连控制服务",
                NotificationManager.IMPORTANCE_LOW
            ).apply {
                description = "保持手机热点与 RoboMaster EP 控制/遥测/图传连接"
            }
            val nm = getSystemService(NotificationManager::class.java)
            nm?.createNotificationChannel(ch)
        }
    }

    private fun buildNotification(content: String): Notification {
        val openIntent = Intent(this, MainActivity::class.java)
        val pi = PendingIntent.getActivity(
            this, 0, openIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setContentTitle("EPCare 机器管家")
            .setContentText(content)
            .setSmallIcon(android.R.drawable.ic_menu_compass)
            .setContentIntent(pi)
            .setOngoing(true)
            .build()
    }
}
