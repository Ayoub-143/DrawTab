plugins {
    id("com.android.application")
}

android {
    namespace = "dev.phonetablet"
    compileSdk = 34

    defaultConfig {
        applicationId = "dev.phonetablet"
        minSdk = 24
        targetSdk = 34
        versionCode = 1
        versionName = "0.1"
    }

    buildTypes {
        release {
            isMinifyEnabled = false
        }
    }
    // Gradle itself runs on JDK 25, but the app is compiled for Java 17 bytecode (what Android
    // supports). Built-in Kotlin takes its jvmTarget from targetCompatibility, so it is 17 as well.
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}
