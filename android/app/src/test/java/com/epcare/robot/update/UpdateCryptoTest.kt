package com.epcare.robot.update

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import java.io.File
import java.io.FileOutputStream
import java.nio.file.Files
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream

class UpdateCryptoTest {

    @Test
    fun compareSemver_ordersVersionsProperly() {
        assertTrue(UpdateCrypto.compareSemver("1.0.1", "1.0.0") > 0)
        assertTrue(UpdateCrypto.compareSemver("1.10.0", "1.2.9") > 0)
        assertEquals(0, UpdateCrypto.compareSemver("1.0.0", "1.0.0"))
        assertTrue(UpdateCrypto.compareSemver("0.9.9", "1.0.0") < 0)
    }

    @Test
    fun sha256AndSafeUnzip_succeedForValidBundle() {
        val tmpRoot = Files.createTempDirectory("epcare_ota_test").toFile()
        try {
            val zipFile = File(tmpRoot, "bundle.zip")
            ZipOutputStream(FileOutputStream(zipFile)).use { zos ->
                zos.putNextEntry(ZipEntry("index.html"))
                zos.write("<html>ok</html>".toByteArray())
                zos.closeEntry()
            }
            val sha = UpdateCrypto.sha256Hex(zipFile)
            assertEquals(64, sha.length)

            val outDir = File(tmpRoot, "extracted")
            UpdateCrypto.safeUnzip(zipFile, outDir)
            assertTrue(File(outDir, "index.html").exists())
            assertEquals("<html>ok</html>", File(outDir, "index.html").readText())
        } finally {
            tmpRoot.deleteRecursively()
        }
    }

    @Test
    fun safeUnzip_blocksZipSlipPathTraversal() {
        val tmpRoot = Files.createTempDirectory("epcare_zipslip_test").toFile()
        try {
            val badZip = File(tmpRoot, "evil.zip")
            ZipOutputStream(FileOutputStream(badZip)).use { zos ->
                zos.putNextEntry(ZipEntry("../../pwned.txt"))
                zos.write("bad".toByteArray())
                zos.closeEntry()
            }
            try {
                UpdateCrypto.safeUnzip(badZip, File(tmpRoot, "out"))
                fail("Expected SecurityException on Zip Slip")
            } catch (expected: SecurityException) {
                assertTrue(expected.message!!.contains("路径穿越"))
            }
        } finally {
            tmpRoot.deleteRecursively()
        }
    }
}
