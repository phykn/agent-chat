plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

// One version for the Mac and the phone, that of pyproject.toml. By its number Android knows what is newer: 0.3.1 is 301.
val version = Regex("""(?m)^version = "(\d+)\.(\d+)\.(\d+)"""").find(rootDir.resolve("../pyproject.toml").readText())!!.destructured.toList()

android {
    namespace = "chat.agent.phone"
    compileSdk = 35
    defaultConfig {
        applicationId = "chat.agent.phone"
        minSdk = 29
        targetSdk = 35
        versionCode = version.fold(0) { all, part -> all * 100 + part.toInt() }
        versionName = version.joinToString(".")
    }
    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "keep.pro")
            // The key of this Mac. An update installs only over an app that was signed with the same one.
            signingConfig = signingConfigs.getByName("debug")
        }
    }
    compileOptions { sourceCompatibility = JavaVersion.VERSION_17; targetCompatibility = JavaVersion.VERSION_17 }
    kotlinOptions { jvmTarget = "17" }
    // What Kotlin and OkHttp bring for tools and for the JVM: nothing here reads it.
    packaging { resources.excludes += setOf("kotlin/**", "okhttp3/**", "META-INF/**", "*.properties", "DebugProbesKt.bin") }
}

dependencies {
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.fragment:fragment-ktx:1.8.5")
    implementation("androidx.biometric:biometric:1.1.0")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("com.journeyapps:zxing-android-embedded:4.3.0")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20240303")
}
