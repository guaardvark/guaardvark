import java.util.Properties

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.kotlin.serialization)
    alias(libs.plugins.ksp)
    alias(libs.plugins.hilt)
}

// Release signing reads a properties file kept outside the repository (storeFile, storePassword,
// keyAlias, keyPassword; a relative storeFile is next to that file). Its path comes from the
// Gradle property guaardvarkUploadProperties (in ~/.gradle/gradle.properties) or the environment
// variable GUAARDVARK_UPLOAD_PROPERTIES; an untracked keystore.properties next to
// settings.gradle.kts is read when neither is set.
val signingPropsFile: File =
    (providers.gradleProperty("guaardvarkUploadProperties").orNull
        ?: providers.environmentVariable("GUAARDVARK_UPLOAD_PROPERTIES").orNull)
        ?.let { File(it) }
        ?: rootProject.file("keystore.properties")
val signingProps = Properties().apply {
    if (signingPropsFile.isFile) signingPropsFile.inputStream().use { load(it) }
}
val releaseSigned = signingProps.getProperty("storeFile") != null

/**
 * The release versionCode: whole minutes since 2026-01-01 UTC, so every release build is newer
 * than the last without a counter to commit (Google Play refuses a versionCode it has seen).
 * -PversionCode=<n> pins it, to rebuild an exact release. Play's ceiling of 2,100,000,000 is
 * some 4,000 years away.
 */
abstract class BuildMinute : ValueSource<Int, ValueSourceParameters.None> {
    override fun obtain(): Int =
        ((System.currentTimeMillis() / 1000 - 1_767_225_600L) / 60).toInt()
}
val releaseVersionCode: Provider<Int> =
    providers.gradleProperty("versionCode").map { it.toInt() }.orElse(providers.of(BuildMinute::class) {})

android {
    namespace = "com.guaardvark.mobile"
    // Compose 1.13 compiles against API 37.1 or newer; targetSdk stays 37.
    compileSdk {
        version = release(37) { minorApiLevel = 2 }
    }

    defaultConfig {
        applicationId = "com.guaardvark.mobile"
        minSdk = 26
        targetSdk = 37
        // Release builds replace this with releaseVersionCode (below); versionName is set by hand
        // for each release people will see.
        versionCode = 1
        versionName = "2.5.0"
        manifestPlaceholders["appLabel"] = "@string/app_name"
        manifestPlaceholders["pairScheme"] = "guaardvark"
    }

    signingConfigs {
        if (releaseSigned) {
            create("release") {
                storeFile = signingPropsFile.resolveSibling(signingProps.getProperty("storeFile"))
                storePassword = signingProps.getProperty("storePassword")
                keyAlias = signingProps.getProperty("keyAlias")
                keyPassword = signingProps.getProperty("keyPassword")
            }
        }
    }

    buildTypes {
        // A test build is its own app beside the installed one: its own package (so its data,
        // machines, keys, notifications and files stay apart), its own name in the launcher, and
        // its own link scheme, so a pairing QR read by the camera never offers the test build.
        debug {
            applicationIdSuffix = ".dev"
            versionNameSuffix = "-dev"
            manifestPlaceholders["appLabel"] = "Guaardvark Dev"
            manifestPlaceholders["pairScheme"] = "guaardvark-dev"
        }
        release {
            // R8 removes unused code and resources and renames the rest (rules in proguard-rules.pro).
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            signingConfig = signingConfigs.findByName("release")
        }
        // The release build as shipped, signed with the debug key so it installs over a debug
        // build on a test phone: the way to try the shrunk app before a release key exists.
        create("minified") {
            initWith(getByName("release"))
            signingConfig = signingConfigs.getByName("debug")
            matchingFallbacks += "release"
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    androidResources {
        localeFilters += listOf("en", "de", "es", "fr", "it", "ja", "ko", "nl", "pl", "pt-rBR", "ru", "zh-rCN")
    }

    testOptions {
        unitTests.isIncludeAndroidResources = true
    }

    // The contract fixtures (copied from the backend's route and emit code) serve the app's tests too.
    sourceSets.getByName("test").resources.srcDir("../core/network/src/test/resources")

    lint {
        abortOnError = true
        warningsAsErrors = false
        // Versions are pinned on purpose in gradle/libs.versions.toml.
        disable += setOf("GradleDependency", "NewerVersionAvailable", "AndroidGradlePluginVersion")
    }

    packaging {
        resources.excludes += setOf("META-INF/INDEX.LIST", "META-INF/DEPENDENCIES", "META-INF/*.kotlin_module")
    }
}

/**
 * Copies the web UI's translations (frontend/src/locales/<lng>/<area>.json) into
 * the build's assets as locales/<lng>/<area>.json. The web UI's files stay the main copy;
 * app/src/main/locale-overlay/<lng>/<area>.json holds only strings the app still shows after
 * the web UI dropped them, and fills keys the web file lacks (a web string always wins).
 */
abstract class CopyWebLocales : DefaultTask() {
    @get:InputDirectory
    @get:PathSensitive(PathSensitivity.RELATIVE)
    abstract val source: DirectoryProperty

    @get:InputDirectory
    @get:PathSensitive(PathSensitivity.RELATIVE)
    abstract val overlay: DirectoryProperty

    @get:OutputDirectory
    abstract val outputDir: DirectoryProperty

    @TaskAction
    fun copy() {
        val out = outputDir.get().asFile.resolve("locales")
        outputDir.get().asFile.deleteRecursively()
        source.get().asFile.listFiles()?.filter { it.isDirectory && !it.name.startsWith("_") }?.forEach { lang ->
            lang.listFiles()?.filter { it.isFile && it.name.endsWith(".json") && !it.name.startsWith("_") }?.forEach { f ->
                val target = out.resolve(lang.name).resolve(f.name)
                target.parentFile.mkdirs()
                f.copyTo(target, overwrite = true)
            }
        }
        overlay.get().asFile.listFiles()?.filter { it.isDirectory }?.forEach { lang ->
            lang.listFiles()?.filter { it.isFile && it.name.endsWith(".json") }?.forEach { f ->
                val target = out.resolve(lang.name).resolve(f.name)
                target.parentFile.mkdirs()
                @Suppress("UNCHECKED_CAST")
                val extra = groovy.json.JsonSlurper().parse(f) as Map<String, Any?>
                @Suppress("UNCHECKED_CAST")
                val base = if (target.exists()) groovy.json.JsonSlurper().parse(target) as MutableMap<String, Any?> else mutableMapOf()
                target.writeText(groovy.json.JsonOutput.toJson(fillMissing(base, extra)))
            }
        }
    }

    private fun fillMissing(base: MutableMap<String, Any?>, extra: Map<String, Any?>): MutableMap<String, Any?> {
        for ((k, v) in extra) {
            val cur = base[k]
            @Suppress("UNCHECKED_CAST")
            when {
                cur == null -> base[k] = v
                cur is Map<*, *> && v is Map<*, *> -> base[k] = fillMissing(LinkedHashMap(cur as Map<String, Any?>), v as Map<String, Any?>)
            }
        }
        return base
    }
}

val copyWebLocales = tasks.register<CopyWebLocales>("copyWebLocales") {
    source.set(rootProject.layout.projectDirectory.dir("../../frontend/src/locales"))
    overlay.set(layout.projectDirectory.dir("src/main/locale-overlay"))
    outputDir.set(layout.buildDirectory.dir("generated/webLocales"))
}

/**
 * Fails the build when the app calls tr("area.path") for a string that has no English text
 * in the copied translations (web locales plus locale-overlay), so a web UI change that drops
 * a key the app still shows cannot ship as a raw key on screen.
 */
abstract class CheckAppStrings : DefaultTask() {
    @get:InputDirectory
    @get:PathSensitive(PathSensitivity.RELATIVE)
    abstract val locales: DirectoryProperty

    @get:InputDirectory
    @get:PathSensitive(PathSensitivity.RELATIVE)
    abstract val sources: DirectoryProperty

    @get:OutputFile
    abstract val report: RegularFileProperty

    @TaskAction
    fun check() {
        val en = locales.get().asFile.resolve("locales/en")
        val areas = HashMap<String, Map<*, *>?>()
        fun has(key: String): Boolean {
            val area = key.substringBefore('.')
            var node: Any? = areas.getOrPut(area) {
                en.resolve("$area.json").takeIf { it.exists() }?.let { groovy.json.JsonSlurper().parse(it) as Map<*, *> }
            } ?: return false
            val parts = key.substringAfter('.').split('.')
            for ((i, part) in parts.withIndex()) {
                val map = node as? Map<*, *> ?: return false
                if (map.containsKey(part)) { node = map[part]; continue }
                return i == parts.lastIndex && map.keys.any { it.toString().startsWith(part + "_") }
            }
            return node is String
        }
        // Keys may carry hyphens ("navigation.items.voice-chat"); a pattern without them skipped those keys unchecked.
        val pattern = Regex("""\btr\("([A-Za-z0-9_-]+\.[A-Za-z0-9_.-]*[A-Za-z0-9_-])"""")
        val missing = sortedSetOf<String>()
        sources.get().asFile.walkTopDown().filter { it.isFile && it.extension == "kt" }.forEach { f ->
            pattern.findAll(f.readText()).forEach { m -> if (!has(m.groupValues[1])) missing += m.groupValues[1] }
        }
        report.get().asFile.writeText(missing.joinToString("\n"))
        if (missing.isNotEmpty()) throw GradleException(
            "The app shows ${missing.size} string(s) with no English text in the web locales or " +
                "app/src/main/locale-overlay:\n  " + missing.joinToString("\n  ")
        )
    }
}

val checkAppStrings = tasks.register<CheckAppStrings>("checkAppStrings") {
    locales.set(copyWebLocales.flatMap { it.outputDir })
    sources.set(layout.projectDirectory.dir("src/main/kotlin"))
    report.set(layout.buildDirectory.file("reports/missing-app-strings.txt"))
}
tasks.named("preBuild") { dependsOn(checkAppStrings) }

androidComponents {
    onVariants { variant ->
        if (variant.buildType == "release") {
            variant.outputs.forEach { it.versionCode.set(releaseVersionCode) }
        }
        variant.sources.assets?.addGeneratedSourceDirectory(copyWebLocales, CopyWebLocales::outputDir)
    }
}

// An unsigned release cannot be uploaded; say so once rather than leave a silent unsigned bundle.
tasks.matching { it.name == "bundleRelease" || it.name == "assembleRelease" }.configureEach {
    val signed = releaseSigned
    doFirst {
        if (!signed) logger.warn("No signing properties found: the release build is unsigned (tools/make_upload_key.sh creates an upload key; README.md, Releasing).")
    }
}

// The app's network layer against a real machine; does nothing unless GX_BASE_URL is set.
tasks.register("liveCheck") {
    group = "verification"
    description = "Runs core:network against GX_BASE_URL (GX_API_KEY optional)."
    dependsOn(":tools:livecheck:run")
}

dependencies {
    implementation(project(":core:network"))

    implementation(libs.androidx.core)
    implementation(libs.androidx.core.splashscreen)
    implementation(libs.androidx.appcompat)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(libs.androidx.navigation.compose)
    implementation(libs.androidx.hilt.navigation.compose)
    implementation(libs.androidx.datastore.preferences)
    implementation(libs.androidx.room.runtime)
    implementation(libs.androidx.room.ktx)
    ksp(libs.androidx.room.compiler)
    implementation(libs.androidx.webkit)
    implementation(libs.androidx.biometric)
    implementation(libs.androidx.glance.appwidget)
    implementation(libs.androidx.glance.material3)
    implementation(libs.androidx.work.runtime)
    implementation(libs.media3.exoplayer)
    implementation(libs.media3.ui)
    implementation(libs.media3.datasource.okhttp)
    implementation(libs.androidx.lifecycle.process)
    implementation(libs.androidx.camera.camera2)
    implementation(libs.androidx.camera.lifecycle)
    implementation(libs.androidx.camera.view)
    implementation(libs.zxing.core)
    implementation(libs.filament.android)
    implementation(libs.filament.gltfio)
    implementation(libs.filament.utils)
    implementation(libs.arcore)

    implementation(platform(libs.compose.bom))
    implementation(libs.compose.ui)
    implementation(libs.compose.ui.tooling.preview)
    implementation(libs.compose.material3)
    implementation(libs.compose.material.icons)
    debugImplementation(libs.compose.ui.tooling)

    implementation(libs.hilt.android)
    ksp(libs.hilt.compiler)

    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.tink.android)
    implementation(libs.coil.compose)
    implementation(libs.coil.network.okhttp)

    testImplementation(libs.junit)
    testImplementation(libs.robolectric)
    testImplementation(libs.androidx.test.core)
    testImplementation(libs.kotlinx.coroutines.test)
    testImplementation(libs.androidx.work.testing)
    testImplementation(libs.okhttp.mockwebserver)
    testImplementation(platform(libs.compose.bom))
    testImplementation(libs.compose.ui.test.junit4)
    debugImplementation(libs.compose.ui.test.manifest)
}
