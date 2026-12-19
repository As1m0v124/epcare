package com.epcare.robot.ui

import android.annotation.SuppressLint
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.VibrationEffect
import android.os.Vibrator
import android.webkit.JavascriptInterface
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import com.epcare.robot.R
import com.epcare.robot.service.EpCareService
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody

/**
 * EPCare 安卓主界面：
 * - 顶部常驻原生安全栏（模式切换、EP 实时状态、快捷配网、快捷更新、红底急停 <50ms）
 * - 主区域全功能 WebView（独立模式加载 127.0.0.1:18000，远程模式加载 Mac :8000）
 * - 支持相册/拍照文件上传（Remote Find / DataHub）、Web UI 热更新无缝重载与 APK 调起安装
 */
class MainActivity : AppCompatActivity() {

    private lateinit var webView: WebView
    private lateinit var tvModeBadge: TextView
    private lateinit var tvEpStatus: TextView
    private lateinit var btnQuickPair: Button
    private lateinit var btnQuickUpdate: Button
    private lateinit var btnNativeEstop: Button

    private var boundService: EpCareService? = null
    private var isBound = false
    private val mainHandler = Handler(Looper.getMainLooper())
    private var fileUploadCallback: ValueCallback<Array<Uri>>? = null
    private val httpClient = OkHttpClient()

    private val filePickerLauncher = registerForActivityResult(
        ActivityResultContracts.GetMultipleContents()
    ) { uris ->
        fileUploadCallback?.onReceiveValue(uris?.toTypedArray() ?: emptyArray())
        fileUploadCallback = null
    }

    private val statusPollRunnable = object : Runnable {
        override fun run() {
            refreshNativeTopBar()
            mainHandler.postDelayed(this, 1500)
        }
    }

    private val serviceConnection = object : ServiceConnection {
        override fun onServiceConnected(name: ComponentName?, service: IBinder?) {
            val svc = (service as EpCareService.LocalBinder).getService()
            boundService = svc
            isBound = true
            svc.uiListener = { event, payload ->
                mainHandler.post { handleServiceUiEvent(event, payload) }
            }
            refreshNativeTopBar()
            loadActiveEndpoint()
            mainHandler.post(statusPollRunnable)
        }

        override fun onServiceDisconnected(name: ComponentName?) {
            boundService?.uiListener = null
            boundService = null
            isBound = false
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)

        webView = findViewById(R.id.webView)
        tvModeBadge = findViewById(R.id.tvModeBadge)
        tvEpStatus = findViewById(R.id.tvEpStatus)
        btnQuickPair = findViewById(R.id.btnQuickPair)
        btnQuickUpdate = findViewById(R.id.btnQuickUpdate)
        btnNativeEstop = findViewById(R.id.btnNativeEstop)

        setupWebView()
        setupTopBarActions()

        val svcIntent = Intent(this, EpCareService::class.java)
        ContextCompat.startForegroundService(this, svcIntent)
        bindService(svcIntent, serviceConnection, Context.BIND_AUTO_CREATE)
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun setupWebView() {
        webView.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            databaseEnabled = true
            allowFileAccess = true
            mixedContentMode = WebSettings.MIXED_CONTENT_ALWAYS_ALLOW
            useWideViewPort = true
            loadWithOverviewMode = true
            cacheMode = WebSettings.LOAD_NO_CACHE
        }
        webView.addJavascriptInterface(EpCareJsBridge(), "EPCareNative")
        webView.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView?, request: WebResourceRequest?): Boolean {
                return false
            }
        }
        webView.webChromeClient = object : WebChromeClient() {
            override fun onShowFileChooser(
                webView: WebView?,
                filePathCallback: ValueCallback<Array<Uri>>?,
                fileChooserParams: FileChooserParams?
            ): Boolean {
                fileUploadCallback?.onReceiveValue(null)
                fileUploadCallback = filePathCallback
                filePickerLauncher.launch("image/*")
                return true
            }
        }
    }

    private fun setupTopBarActions() {
        tvModeBadge.setOnClickListener {
            val svc = boundService ?: return@setOnClickListener
            val options = arrayOf(
                "📱 手机独立热点直连模式（127.0.0.1:${EpCareService.LOCAL_PORT}）",
                "🖥️ 远程 Mac Hub 模式（${svc.config.remoteHubUrl}）"
            )
            AlertDialog.Builder(this)
                .setTitle("切换运行模式")
                .setItems(options) { _, which ->
                    svc.config.appMode = if (which == 0) "standalone" else "remote_hub"
                    refreshNativeTopBar()
                    loadActiveEndpoint()
                }
                .setNegativeButton("取消", null)
                .show()
        }

        btnQuickPair.setOnClickListener {
            val svc = boundService ?: return@setOnClickListener
            if (svc.config.appMode != "standalone") {
                svc.config.appMode = "standalone"
                loadActiveEndpoint()
            }
            webView.evaluateJavascript("if (window.nav) nav('device'); if (window.openPairPanel) openPairPanel();", null)
        }

        btnQuickUpdate.setOnClickListener {
            val svc = boundService ?: return@setOnClickListener
            if (svc.config.appMode != "standalone") {
                svc.config.appMode = "standalone"
                loadActiveEndpoint()
            }
            webView.evaluateJavascript("if (window.nav) nav('device'); if (window.openUpdatePanel) openUpdatePanel();", null)
        }

        btnNativeEstop.setOnClickListener {
            vibrateShort(70)
            val svc = boundService ?: return@setOnClickListener
            if (svc.config.appMode == "standalone") {
                svc.driver.estop()
                Toast.makeText(this, "⛔ 已触发本地硬件急停（<50ms）", Toast.LENGTH_SHORT).show()
                refreshNativeTopBar()
            } else {
                val url = svc.config.remoteHubUrl.trimEnd('/') + "/api/control/estop"
                Thread {
                    try {
                        httpClient.newCall(Request.Builder().url(url).post("{}".toRequestBody()).build()).execute().close()
                    } catch (_: Exception) {}
                }.start()
                Toast.makeText(this, "⛔ 已向远程 Hub 发送急停", Toast.LENGTH_SHORT).show()
            }
            webView.evaluateJavascript("if (window.pollState) pollState(true);", null)
        }
    }

    private fun loadActiveEndpoint() {
        val svc = boundService ?: return
        val url = if (svc.config.appMode == "remote_hub" && svc.config.remoteHubUrl.startsWith("http")) {
            svc.config.remoteHubUrl
        } else {
            "http://127.0.0.1:${EpCareService.LOCAL_PORT}/"
        }
        webView.loadUrl(url)
    }

    private fun refreshNativeTopBar() {
        val svc = boundService ?: return
        val isStandalone = svc.config.appMode == "standalone"
        tvModeBadge.text = if (isStandalone) getString(R.string.mode_standalone) else getString(R.string.mode_remote)
        if (!isStandalone) {
            tvEpStatus.text = "远程：${svc.config.remoteHubUrl}"
            return
        }
        val d = svc.driver
        tvEpStatus.text = when {
            d.estopActive -> "⛔ 急停锁定 · v${svc.updater.activeWebVersion()}"
            d.connected -> "EP已连(${d.mode}${d.epIp?.let { " $it" } ?: ""}) · 🔋${d.battery ?: "--"}%"
            else -> "未连EP · 点📡配网或「设备与安全」"
        }
    }

    private fun handleServiceUiEvent(event: String, payload: String) {
        when (event) {
            "reload_web" -> {
                Toast.makeText(this, "界面已切换至 v$payload，正在重载…", Toast.LENGTH_SHORT).show()
                webView.clearCache(true)
                loadActiveEndpoint()
            }
            "mode_changed" -> {
                refreshNativeTopBar()
                loadActiveEndpoint()
            }
            "install_apk" -> {
                try {
                    val res = boundService?.updater?.triggerApkInstall(this)
                    Toast.makeText(this, res?.optString("message", "正在安装 APK") ?: "正在安装", Toast.LENGTH_LONG).show()
                } catch (e: Exception) {
                    Toast.makeText(this, "调起安装失败：${e.message}", Toast.LENGTH_LONG).show()
                }
            }
            "estop", "robot_state" -> refreshNativeTopBar()
        }
    }

    private fun vibrateShort(ms: Long) {
        try {
            val v = getSystemService(Context.VIBRATOR_SERVICE) as? Vibrator ?: return
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                v.vibrate(VibrationEffect.createOneShot(ms, VibrationEffect.DEFAULT_AMPLITUDE))
            } else {
                @Suppress("DEPRECATION")
                v.vibrate(ms)
            }
        } catch (_: Exception) {
        }
    }

    inner class EpCareJsBridge {
        @JavascriptInterface
        fun haptic(ms: Long) {
            vibrateShort(ms.coerceIn(10, 120))
        }

        @JavascriptInterface
        fun reloadWebView() {
            mainHandler.post {
                webView.clearCache(true)
                loadActiveEndpoint()
            }
        }

        @JavascriptInterface
        fun installDownloadedApk() {
            mainHandler.post { handleServiceUiEvent("install_apk", "") }
        }
    }

    override fun onDestroy() {
        mainHandler.removeCallbacks(statusPollRunnable)
        if (isBound) {
            boundService?.uiListener = null
            unbindService(serviceConnection)
            isBound = false
        }
        super.onDestroy()
    }
}
