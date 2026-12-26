import org.jetbrains.kotlin.gradle.dsl.JvmTarget

// Plain Kotlin. Nothing here may depend on Android, so it builds and tests with a JDK alone.
// It runs on Android 7 (API 24), so avoid Java APIs newer than that (java.time, java.util.Base64).
plugins {
    alias(libs.plugins.kotlin.jvm)
    alias(libs.plugins.kotlin.serialization)
}

java {
    sourceCompatibility = JavaVersion.VERSION_17
    targetCompatibility = JavaVersion.VERSION_17
}

kotlin {
    compilerOptions {
        jvmTarget = JvmTarget.JVM_17
        freeCompilerArgs.add("-Xjdk-release=17")
    }
}

dependencies {
    api(libs.kotlinx.coroutines.core)
    api(libs.okhttp)
    implementation(libs.kotlinx.serialization.json)
    implementation(libs.qrcodegen)

    testImplementation(libs.kotlin.test.junit)
    testImplementation(libs.kotlinx.coroutines.test)
    testImplementation(libs.okhttp.mockwebserver)
    testImplementation(libs.okhttp.tls)
    testImplementation(libs.zxing.core)
}

tasks.test {
    // The server's tests and these read the same example answers. No copies.
    val contracts = rootProject.layout.projectDirectory.dir("../contracts/native-app")
    inputs.files(fileTree(contracts)).withPropertyName("contracts").withPathSensitivity(PathSensitivity.RELATIVE)
    systemProperty("contracts.dir", contracts.asFile.absolutePath)
    testLogging {
        events("failed")
        exceptionFormat = org.gradle.api.tasks.testing.logging.TestExceptionFormat.FULL
    }
}
