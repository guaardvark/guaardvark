package com.guaardvark.mobile

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/** The backup exclusions and the network security config, as shipped. */
class SecurityConfigTest {
    private val res = generateSequence(File("").absoluteFile) { it.parentFile }
        .map { File(it, "src/main/res/xml") }
        .firstOrNull { it.isDirectory }
        ?: File("app/src/main/res/xml")

    /** src/main, holding res/ and AndroidManifest.xml. */
    private val mainDir: File = res.absoluteFile.parentFile?.parentFile ?: error("no src/main above $res")

    private val secrets = listOf(
        """domain="sharedpref" path="gx_secrets.xml"""",
        """domain="sharedpref" path="gx_keyset.xml"""",
        """domain="database" path="gx_cache.db"""",
        """domain="database" path="gx_cache.db-wal"""",
        """domain="database" path="gx_cache.db-shm"""",
        """domain="root" path="app_webview/"""",
    )

    @Test fun credentialsNeverLeaveThePhone() {
        val extraction = File(res, "data_extraction_rules.xml").readText()
        val cloud = extraction.substringAfter("<cloud-backup>").substringBefore("</cloud-backup>")
        val transfer = extraction.substringAfter("<device-transfer>").substringBefore("</device-transfer>")
        val legacy = File(res, "backup_rules.xml").readText()
        for (s in secrets) {
            assertTrue("cloud backup: $s", cloud.contains("<exclude $s"))
            assertTrue("device transfer: $s", transfer.contains("<exclude $s"))
            assertTrue("full backup: $s", legacy.contains("<exclude $s"))
        }
    }

    @Test fun systemTrustOnly() {
        val nsc = File(res, "network_security_config.xml").readText()
        assertTrue(nsc.contains("""<certificates src="system" />"""))
        assertFalse("no user-added CAs", nsc.contains("src=\"user\""))
        assertFalse("no pinning overrides or debug trust", nsc.contains("debug-overrides"))
    }

    @Test fun manifestWiresThemIn() {
        val manifest = File(mainDir, "AndroidManifest.xml").readText()
        assertTrue(manifest.contains("""android:dataExtractionRules="@xml/data_extraction_rules""""))
        assertTrue(manifest.contains("""android:fullBackupContent="@xml/backup_rules""""))
        assertTrue(manifest.contains("""android:networkSecurityConfig="@xml/network_security_config""""))
        assertFalse("no JavaScript bridge", File(mainDir, "kotlin").walk()
            .filter { it.isFile }.any { it.readText().contains("addJavascriptInterface") })
    }

    /** The hand-off cache and the camera captures a create screen asks for; nothing else. */
    @Test fun fileProviderExposesOnlyTheHandOffCache() {
        val paths = File(res, "file_paths.xml").readText()
        val entries = Regex("""<([a-z-]+-path)\s+name="([^"]+)"\s+path="([^"]*)"""").findAll(paths).map { it.groupValues.drop(1) }.toList()
        assertTrue(entries == listOf(listOf("cache-path", "shared", "shared/"), listOf("cache-path", "captures", "captures/")))
        val manifest = File(mainDir, "AndroidManifest.xml").readText()
        val provider = manifest.substringAfter("androidx.core.content.FileProvider").substringBefore("</provider>")
        assertTrue(provider.contains("""android:exported="false""""))
        assertTrue(provider.contains("""android:grantUriPermissions="true""""))
    }

    @Test fun servicesAreNotExported() {
        val manifest = File(mainDir, "AndroidManifest.xml").readText()
        for (name in listOf(".share.ShareUploadService", ".notify.LongJobService")) {
            val block = manifest.substringAfter("android:name=\"$name\"").substringBefore("/>")
            assertTrue(name, block.contains("""android:exported="false""""))
        }
    }

    /** mobile/android, where settings.gradle.kts is. */
    private val project = generateSequence(File("").absoluteFile) { it.parentFile }
        .first { File(it, "settings.gradle.kts").isFile && File(it, "app").isDirectory }

    /**
     * The policy lives in one place: cleartext is allowed by the base config only because the app
     * checks the address itself (HomeNetwork), so no domain, and no manifest flag, may widen it.
     */
    @Test fun cleartextIsDecidedInOnePlace() {
        val nsc = File(res, "network_security_config.xml").readText()
        assertTrue(Regex("<base-config").findAll(nsc).count() == 1)
        assertFalse("no per-domain exceptions", nsc.contains("<domain-config"))
        assertFalse("no pins that could go stale here; PinnedTls checks the machine's certificate", nsc.contains("<pin-set"))
        val manifest = File(mainDir, "AndroidManifest.xml").readText()
        assertFalse(manifest.contains("usesCleartextTraffic"))
        assertFalse(manifest.contains("android:debuggable"))
        val debugManifest = File(mainDir, "../debug/AndroidManifest.xml")
        if (debugManifest.isFile) assertFalse(debugManifest.readText().contains("networkSecurityConfig"))
    }

    /** Release signing comes from a file outside the repository; the build script holds no secret. */
    @Test fun noSigningSecretsInTheBuild() {
        val build = File(project, "app/build.gradle.kts").readText()
        for (key in listOf("storePassword", "keyPassword", "keyAlias", "storeFile")) {
            assertFalse("$key is read from the properties file, not written here", Regex("""$key\s*=\s*"""").containsMatchIn(build))
        }
        val props = File(project, "gradle.properties").readText()
        assertFalse(Regex("""(?i)(password|secret|token|api[_.-]?key|signing)""").containsMatchIn(props))
    }

    @Test fun signingAndMachineFilesAreIgnored() {
        val ignored = File(project, ".gitignore").readLines().map { it.trim() }.toSet()
        for (entry in listOf("local.properties", "keystore.properties", "*.jks", "*.keystore", "*.p12", "*.pfx", "google-services.json", ".env")) {
            assertTrue("$entry in mobile/android/.gitignore", entry in ignored)
        }
    }
}
