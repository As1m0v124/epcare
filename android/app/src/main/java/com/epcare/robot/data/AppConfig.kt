package com.epcare.robot.data

import android.content.Context
import com.epcare.robot.BuildConfig
import org.json.JSONObject

/**
 * 持久化应用配置：
 * - appMode: "standalone"（手机独立热点直连）| "remote_hub"（远程连接 Mac :8000）
 * - remoteHubUrl: Mac 后端地址（如 http://192.168.1.10:8000）
 * - inferUrl / inferKey: 可选 Windows RTX 5070 推理地址（如 http://192.168.x.x:8010）
 * - lastEpIp / hotspotSsid / hotspotPassword: 热点配网与直连记忆
 * - updateManifestUrl: 热更新与 APK 自更新清单 URL（默认 GitHub，可改局域网地址）
 */
class AppConfig(context: Context) {
    private val prefs = context.getSharedPreferences("epcare_android_cfg", Context.MODE_PRIVATE)

    var appMode: String
        get() = prefs.getString("app_mode", "standalone") ?: "standalone"
        set(v) { prefs.edit().putString("app_mode", if (v == "remote_hub") "remote_hub" else "standalone").apply() }

    var remoteHubUrl: String
        get() = prefs.getString("remote_hub_url", "http://192.168.1.100:8000") ?: ""
        set(v) { prefs.edit().putString("remote_hub_url", v.trim().trimEnd('/')).apply() }

    var inferUrl: String
        get() = prefs.getString("infer_url", "") ?: ""
        set(v) { prefs.edit().putString("infer_url", v.trim().trimEnd('/')).apply() }

    var inferKey: String
        get() = prefs.getString("infer_key", "epcare-demo-key") ?: "epcare-demo-key"
        set(v) { prefs.edit().putString("infer_key", v.trim()).apply() }

    var lastEpIp: String
        get() = prefs.getString("last_ep_ip", "") ?: ""
        set(v) { prefs.edit().putString("last_ep_ip", v.trim()).apply() }

    var hotspotSsid: String
        get() = prefs.getString("hotspot_ssid", "") ?: ""
        set(v) { prefs.edit().putString("hotspot_ssid", v.trim()).apply() }

    var hotspotPassword: String
        get() = prefs.getString("hotspot_password", "") ?: ""
        set(v) { prefs.edit().putString("hotspot_password", v).apply() }

    var updateManifestUrl: String
        get() = prefs.getString("update_manifest_url", BuildConfig.DEFAULT_MANIFEST_URL)
            ?: BuildConfig.DEFAULT_MANIFEST_URL
        set(v) {
            val cleaned = v.trim()
            prefs.edit().putString(
                "update_manifest_url",
                cleaned.ifEmpty { BuildConfig.DEFAULT_MANIFEST_URL }
            ).apply()
        }

    var ledgerEnabled: Boolean
        get() = prefs.getBoolean("ledger_enabled", true)
        set(v) { prefs.edit().putBoolean("ledger_enabled", v).apply() }

    fun toJson(): JSONObject = JSONObject().apply {
        put("app_mode", appMode)
        put("remote_hub_url", remoteHubUrl)
        put("infer_url", inferUrl)
        put("infer_key", inferKey)
        put("last_ep_ip", lastEpIp)
        put("hotspot_ssid", hotspotSsid)
        put("hotspot_password", hotspotPassword)
        put("update_manifest_url", updateManifestUrl)
        put("default_manifest_url", BuildConfig.DEFAULT_MANIFEST_URL)
        put("ledger_enabled", ledgerEnabled)
        put("app_version_name", BuildConfig.VERSION_NAME)
        put("app_version_code", BuildConfig.VERSION_CODE)
    }

    fun updateFromJson(obj: JSONObject) {
        if (obj.has("app_mode")) appMode = obj.optString("app_mode", appMode)
        if (obj.has("remote_hub_url")) remoteHubUrl = obj.optString("remote_hub_url", remoteHubUrl)
        if (obj.has("infer_url")) inferUrl = obj.optString("infer_url", inferUrl)
        if (obj.has("infer_key")) inferKey = obj.optString("infer_key", inferKey)
        if (obj.has("last_ep_ip")) lastEpIp = obj.optString("last_ep_ip", lastEpIp)
        if (obj.has("hotspot_ssid")) hotspotSsid = obj.optString("hotspot_ssid", hotspotSsid)
        if (obj.has("hotspot_password")) hotspotPassword = obj.optString("hotspot_password", hotspotPassword)
        if (obj.has("update_manifest_url")) updateManifestUrl = obj.optString("update_manifest_url", updateManifestUrl)
        if (obj.has("ledger_enabled")) ledgerEnabled = obj.optBoolean("ledger_enabled", ledgerEnabled)
    }
}
