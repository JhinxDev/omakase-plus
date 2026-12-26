import java.util.Properties

pluginManagement {
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}

dependencyResolutionManagement {
    repositoriesMode = RepositoriesMode.FAIL_ON_PROJECT_REPOS
    repositories {
        google()
        mavenCentral()
    }
}

rootProject.name = "omakase-plus-android"

include(":core")

// The other modules need the Android SDK. Without one, :core still builds and tests.
fun sdkFromLocalProperties(): String? {
    val file = settingsDir.resolve("local.properties")
    if (!file.isFile) return null
    val properties = Properties()
    file.inputStream().use(properties::load)
    return properties.getProperty("sdk.dir")
}

val androidSdk = listOf(
    System.getenv("ANDROID_HOME"),
    System.getenv("ANDROID_SDK_ROOT"),
    sdkFromLocalProperties(),
).firstOrNull { !it.isNullOrBlank() && file(it).isDirectory }

if (androidSdk != null) {
    include(":ui-tv", ":ui-phone", ":app")
} else {
    println("No Android SDK found: only :core is included. Set ANDROID_HOME or sdk.dir in local.properties to build the app.")
}
