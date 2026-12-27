plugins {
    // AGP 9 needs Gradle 9.1+, which is the first Gradle that can run on JDK 25.
    // Kotlin support is built into AGP 9, so there is no separate Kotlin plugin any more.
    id("com.android.application") version "9.0.1" apply false
}
