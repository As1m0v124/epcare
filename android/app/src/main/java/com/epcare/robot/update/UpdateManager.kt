package com.epcare.robot.update

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.core.content.FileProvider
import com.epcare.robot.BuildConfig
import com.epcare.robot.data.AppConfig
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream
import java.security.MessageDigest
import java.util.concurrent.TimeUnit
import java.util.zip.ZipInputStream

/**
 * 纯 Kotlin 更新校验与解压安全工具（支持 JVM 单元测试）：
 * - SHA-256 流式校验
 * - Zip Slip 路径穿越防护解压
 * - 版本号比较
 */
object UpdateCrypto {
    fun sha256Hex(file: File): String {
        val md = MessageDigest.getInstance("SHA-256")
        FileInputStream(file).use { fis ->
            val buf = ByteArray(16384)
            while (true) {
                val n = fis.read(buf)
                if (n <= 0) break
                md.update(buf, 0, n)
            }
        }
        return md.digest().joinToString("") { "%02x".format(it) }
    }

    fun sha256Hex(bytes: ByteArray): String {
        val md = MessageDigest.getInstance("SHA-256")
        return md.digest(bytes).joinToString("") { "%02x".format(it) }
    }

    fun safeUnzip(zipFile: File, destDir: File) {
        destDir.mkdirs()
        val canonicalDest = destDir.canonicalPath + File.separator
        ZipInputStream(FileInputStream(zipFile)).use { zis ->
            while (true) {
                val entry = zis.nextEntry ?: break
                val target = File(destDir, entry.name)
                val canonicalTarget = target.canonicalPath
                if (!canonicalTarget.startsWith(canonicalDest)) {
                    throw SecurityException("检测到非法压缩包路径穿越：${entry.name}")
                }
                if (entry.isDirectory) {
                    target.mkdirs()
                } else {
                    target.parentFile?.mkdirs()
                    FileOutputStream(target).use { fos ->
                        val buf = ByteArray(8192)
                        while (true) {
                            val n = zis.read(buf)
                            if (n <= 0) break
                            fos.write(buf, 0, n)
                        }
                    }
                }
                zis.closeEntry()
            }
        }
    }

    fun compareSemver(a: String, b: String): Int {
        val pa = a.split(".").map { it.filter(Char::isDigit).toIntOrNull() ?: 0 }
        val pb = b.split(".").map { it.filter(Char::isDigit).toIntOrNull() ?: 0 }
        val maxLen = maxOf(pa.size, pb.size)
        for (i in 0 until maxLen) {
            val va = pa.getOrElse(i) { 0 }
            val vb = pb.getOrElse(i) { 0 }
            if (va != vb) return va.compareTo(vb)
        }
        return 0
    }
}

/**
 * 双层 OTA 更新管理器：
 * 1) Layer 1 - Web UI / 配置热更新（web_bundle.zip -> SHA-256 -> 安全解压 -> 原子切换 + 一键回滚）
 * 2) Layer 2 - 原生 APK 在线自更新（下载 APK -> SHA-256 -> FileProvider 调起系统安装器）
 */
class UpdateManager(
    private val context: Context,
    private val config: AppConfig
) {
    private val prefs = context.getSharedPreferences("epcare_ota_state", Context.MODE_PRIVATE)
    private val http = OkHttpClient.Builder()
        .connectTimeout(12, TimeUnit.SECONDS)
        .readTimeout(60, TimeUnit.SECONDS)
        .build()

    private val webReleasesRoot = File(context.filesDir, "web_releases")
    private val builtinDir = File(webReleasesRoot, "builtin")
    private val apkDir = File(context.filesDir, "apk_updates")

    @Volatile
    private var lastManifest: JSONObject? = null
    @Volatile
    private var downloadedApkFile: File? = null

    init {
        ensureBuiltinWebExtracted()
    }

    fun ensureBuiltinWebExtracted() {
        val stampedVer = prefs.getString("builtin_extracted_ver", "")
        val marker = File(builtinDir, "index.html")
        if (stampedVer == BuildConfig.WEB_BUNDLE_VERSION && marker.exists()) return
        builtinDir.deleteRecursively()
        builtinDir.mkdirs()
        copyAssetDir("web", builtinDir)
        prefs.edit().putString("builtin_extracted_ver", BuildConfig.WEB_BUNDLE_VERSION).apply()
        if (prefs.getString("active_web_dir", null).isNullOrBlank()) {
            prefs.edit()
                .putString("active_web_dir", builtinDir.absolutePath)
                .putString("active_web_version", BuildConfig.WEB_BUNDLE_VERSION)
                .apply()
        }
    }

    private fun copyAssetDir(assetPath: String, outDir: File) {
        val list = context.assets.list(assetPath) ?: return
        if (list.isEmpty()) {
            // It's a file
            outDir.parentFile?.mkdirs()
            context.assets.open(assetPath).use { inp ->
                FileOutputStream(outDir).use { out -> inp.copyTo(out) }
            }
            return
        }
        outDir.mkdirs()
        for (name in list) {
            val childAsset = if (assetPath.isEmpty()) name else "$assetPath/$name"
            val childOut = File(outDir, name)
            val sub = context.assets.list(childAsset)
            if (sub != null && sub.isNotEmpty()) {
                copyAssetDir(childAsset, childOut)
            } else {
                context.assets.open(childAsset).use { inp ->
                    FileOutputStream(childOut).use { out -> inp.copyTo(out) }
                }
            }
        }
    }

    fun getActiveWebDir(): File {
        val path = prefs.getString("active_web_dir", null)
        if (!path.isNullOrBlank()) {
            val f = File(path)
            if (File(f, "index.html").exists()) return f
        }
        ensureBuiltinWebExtracted()
        return builtinDir
    }

    fun activeWebVersion(): String =
        prefs.getString("active_web_version", BuildConfig.WEB_BUNDLE_VERSION) ?: BuildConfig.WEB_BUNDLE_VERSION

    fun previousWebDir(): File? {
        val p = prefs.getString("prev_web_dir", null) ?: return null
        val f = File(p)
        return if (File(f, "index.html").exists()) f else null
    }

    fun statusJson(): JSONObject = JSONObject().apply {
        put("app_version_code", BuildConfig.VERSION_CODE)
        put("app_version_name", BuildConfig.VERSION_NAME)
        put("builtin_web_version", BuildConfig.WEB_BUNDLE_VERSION)
        put("active_web_version", activeWebVersion())
        put("active_web_dir", getActiveWebDir().name)
        put("can_rollback_web", previousWebDir() != null)
        put("manifest_url", config.updateManifestUrl)
        put("downloaded_apk", downloadedApkFile?.takeIf { it.exists() }?.name ?: JSONObject.NULL)
        put("last_manifest", lastManifest ?: JSONObject.NULL)
    }

    fun checkUpdate(customUrl: String? = null): JSONObject {
        val url = customUrl?.trim()?.takeIf { it.isNotEmpty() } ?: config.updateManifestUrl
        val req = Request.Builder().url(url).get().build()
        val manifestText = http.newCall(req).execute().use { resp ->
            if (!resp.isSuccessful) throw IllegalStateException("获取更新清单失败：HTTP ${resp.code}")
            resp.body?.string() ?: throw IllegalStateException("更新清单为空")
        }
        val manifest = JSONObject(manifestText)
        lastManifest = manifest

        val webObj = manifest.optJSONObject("web_bundle")
        val apkObj = manifest.optJSONObject("apk")
        val remoteWebVer = webObj?.optString("version", "") ?: ""
        val minAppCode = webObj?.optInt("min_app_version_code", 1) ?: 1
        val webAvailable = remoteWebVer.isNotEmpty() &&
            BuildConfig.VERSION_CODE >= minAppCode &&
            UpdateCrypto.compareSemver(remoteWebVer, activeWebVersion()) > 0

        val remoteApkCode = apkObj?.optInt("version_code", 0) ?: 0
        val apkAvailable = remoteApkCode > BuildConfig.VERSION_CODE

        return JSONObject().apply {
            put("ok", true)
            put("manifest_url", url)
            put("web_update_available", webAvailable)
            put("apk_update_available", apkAvailable)
            put("current_web_version", activeWebVersion())
            put("current_app_version_code", BuildConfig.VERSION_CODE)
            put("current_app_version_name", BuildConfig.VERSION_NAME)
            put("manifest", manifest)
        }
    }

    fun applyWebUpdate(urlOverride: String? = null, sha256Override: String? = null, versionOverride: String? = null): JSONObject {
        val manifest = lastManifest ?: checkUpdate().getJSONObject("manifest")
        val webObj = manifest.optJSONObject("web_bundle")
            ?: throw IllegalStateException("清单中缺少 web_bundle 字段")
        val downloadUrl = urlOverride?.takeIf { it.isNotBlank() } ?: webObj.optString("url", "")
        val expectedSha = sha256Override?.takeIf { it.isNotBlank() } ?: webObj.optString("sha256", "")
        val version = versionOverride?.takeIf { it.isNotBlank() } ?: webObj.optString("version", "custom")
        if (downloadUrl.isBlank()) throw IllegalStateException("缺少 web_bundle 下载地址")

        val tmpZip = File(context.cacheDir, "web_bundle_${System.currentTimeMillis()}.zip")
        try {
            downloadFile(downloadUrl, tmpZip)
            val actualSha = UpdateCrypto.sha256Hex(tmpZip)
            if (expectedSha.isNotBlank() && !actualSha.equals(expectedSha, ignoreCase = true)) {
                throw SecurityException("web_bundle SHA-256 校验失败：期望 $expectedSha，实际 $actualSha")
            }
            val safeVerName = version.replace(Regex("[^a-zA-Z0-9._-]"), "_")
            val targetDir = File(webReleasesRoot, "v_${safeVerName}_${System.currentTimeMillis()}")
            UpdateCrypto.safeUnzip(tmpZip, targetDir)

            if (!File(targetDir, "index.html").exists()) {
                targetDir.deleteRecursively()
                throw IllegalStateException("热更新包缺少 index.html，已自动拒绝切换")
            }

            val curDir = getActiveWebDir()
            val curVer = activeWebVersion()
            prefs.edit()
                .putString("prev_web_dir", curDir.absolutePath)
                .putString("prev_web_version", curVer)
                .putString("active_web_dir", targetDir.absolutePath)
                .putString("active_web_version", version)
                .apply()

            return JSONObject().apply {
                put("ok", true)
                put("active_web_version", version)
                put("previous_web_version", curVer)
                put("sha256", actualSha)
                put("message", "前端热更新至 v$version 成功，即将重载界面")
            }
        } finally {
            tmpZip.delete()
        }
    }

    fun rollbackWebUpdate(): JSONObject {
        val prev = previousWebDir()
        val target = prev ?: builtinDir
        val targetVer = if (prev != null) {
            prefs.getString("prev_web_version", BuildConfig.WEB_BUNDLE_VERSION) ?: BuildConfig.WEB_BUNDLE_VERSION
        } else {
            BuildConfig.WEB_BUNDLE_VERSION
        }
        prefs.edit()
            .putString("active_web_dir", target.absolutePath)
            .putString("active_web_version", targetVer)
            .remove("prev_web_dir")
            .remove("prev_web_version")
            .apply()
        return JSONObject().apply {
            put("ok", true)
            put("active_web_version", targetVer)
            put("message", "已回滚界面至 v$targetVer")
        }
    }

    fun downloadApk(urlOverride: String? = null, sha256Override: String? = null): JSONObject {
        val manifest = lastManifest ?: checkUpdate().getJSONObject("manifest")
        val apkObj = manifest.optJSONObject("apk")
            ?: throw IllegalStateException("清单中缺少 apk 字段")
        val downloadUrl = urlOverride?.takeIf { it.isNotBlank() } ?: apkObj.optString("url", "")
        val expectedSha = sha256Override?.takeIf { it.isNotBlank() } ?: apkObj.optString("sha256", "")
        val versionName = apkObj.optString("version_name", "update")
        if (downloadUrl.isBlank()) throw IllegalStateException("缺少 APK 下载地址")

        apkDir.mkdirs()
        val outFile = File(apkDir, "epcare_${versionName.replace(Regex("[^a-zA-Z0-9._-]"), "_")}.apk")
        downloadFile(downloadUrl, outFile)
        val actualSha = UpdateCrypto.sha256Hex(outFile)
        if (expectedSha.isNotBlank() && !actualSha.equals(expectedSha, ignoreCase = true)) {
            outFile.delete()
            throw SecurityException("APK SHA-256 校验失败：期望 $expectedSha，实际 $actualSha")
        }
        downloadedApkFile = outFile
        return JSONObject().apply {
            put("ok", true)
            put("file", outFile.name)
            put("size_bytes", outFile.length())
            put("sha256", actualSha)
            put("message", "APK 下载并校验通过，请点击「立即安装」")
        }
    }

    fun triggerApkInstall(activityContext: Context): JSONObject {
        val apkFile = downloadedApkFile?.takeIf { it.exists() }
            ?: apkDir.listFiles()?.filter { it.name.endsWith(".apk") }?.maxByOrNull { it.lastModified() }
            ?: throw IllegalStateException("尚未下载更新 APK")

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && !activityContext.packageManager.canRequestPackageInstalls()) {
            val permIntent = Intent(
                Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                Uri.parse("package:${activityContext.packageName}")
            ).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            activityContext.startActivity(permIntent)
            return JSONObject().apply {
                put("ok", false)
                put("need_permission", true)
                put("message", "请在系统设置中允许「安装未知应用」，返回后再点一次「立即安装」")
            }
        }

        val apkUri = FileProvider.getUriForFile(
            activityContext,
            "${activityContext.packageName}.fileprovider",
            apkFile
        )
        val intent = Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(apkUri, "application/vnd.android.package-archive")
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        activityContext.startActivity(intent)
        return JSONObject().apply {
            put("ok", true)
            put("file", apkFile.name)
            put("message", "已调起系统安装器：${apkFile.name}")
        }
    }

    private fun downloadFile(url: String, dest: File) {
        val req = Request.Builder().url(url).get().build()
        http.newCall(req).execute().use { resp ->
            if (!resp.isSuccessful) throw IllegalStateException("下载失败 HTTP ${resp.code}: $url")
            val body = resp.body ?: throw IllegalStateException("下载响应体为空")
            dest.parentFile?.mkdirs()
            FileOutputStream(dest).use { fos ->
                body.byteStream().use { inp -> inp.copyTo(fos) }
            }
        }
    }
}
