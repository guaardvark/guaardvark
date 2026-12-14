import org.jetbrains.kotlin.gradle.dsl.JvmTarget

plugins {
    alias(libs.plugins.kotlin.jvm)
    application
}

java {
    sourceCompatibility = JavaVersion.VERSION_17
    targetCompatibility = JavaVersion.VERSION_17
}

kotlin { compilerOptions { jvmTarget.set(JvmTarget.JVM_17) } }

dependencies {
    implementation(project(":core:network"))
    implementation(libs.android.json)
}

application {
    mainClass.set("com.guaardvark.mobile.livecheck.LiveCheckKt")
}

// Runs only against a real machine: GX_BASE_URL=http://<address>:5000 (GX_API_KEY optional).
tasks.named<JavaExec>("run") {
    onlyIf("GX_BASE_URL is set") { !System.getenv("GX_BASE_URL").isNullOrBlank() }
    environment("GX_BASE_URL", System.getenv("GX_BASE_URL") ?: "")
    System.getenv("GX_API_KEY")?.let { environment("GX_API_KEY", it) }
    System.getenv("GX_UI_PORT")?.let { environment("GX_UI_PORT", it) }
}

// The proof the app asks for before it keeps an address from the away-from-home code:
// GX_PROVE_URL=http://127.0.0.1:8213 GX_PHONE_TOKEN=<a paired phone's token>.
tasks.register<JavaExec>("proveCheck") {
    onlyIf("GX_PROVE_URL is set") { !System.getenv("GX_PROVE_URL").isNullOrBlank() }
    classpath = sourceSets["main"].runtimeClasspath
    mainClass.set("com.guaardvark.mobile.livecheck.prove.ProveCheckKt")
}

// Read-only: the Code screens' GETs through the app's DTOs. GX_BASE_URL=http://<address>:5000, GX_API_KEY optional.
tasks.register<JavaExec>("codeScreensCheck") {
    onlyIf("GX_BASE_URL is set") { !System.getenv("GX_BASE_URL").isNullOrBlank() }
    classpath = sourceSets["main"].runtimeClasspath
    mainClass.set("com.guaardvark.mobile.livecheck.code.CodeScreensCheckKt")
}
