import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

// Adresse du serveur et clé : propres à chaque poste, dans android/electron.properties (jamais versionné).
// Sans ce fichier : le serveur de développement du Mac vu depuis l'émulateur (10.0.2.2), sans clé.
val local = Properties().apply {
    rootProject.file("electron.properties").takeIf { it.exists() }?.inputStream()?.use { load(it) }
}

fun quoted(s: String) = "\"" + s.replace("\\", "\\\\").replace("\"", "\\\"") + "\""

// un numéro qui monte à chaque construction, comme sur iPhone ; 1 hors d'un dépôt git
val commits = providers.exec {
    commandLine("git", "rev-list", "--count", "HEAD")
    isIgnoreExitValue = true
}.standardOutput.asText.map { it.trim().toIntOrNull() ?: 1 }

android {
    namespace = "com.cajyl.electronlibre"
    compileSdk = 36

    defaultConfig {
        applicationId = "com.cajyl.electronlibre"
        minSdk = 29
        targetSdk = 36
        versionCode = commits.get()
        versionName = "0.1"
        buildConfigField("String", "SERVER_URL", quoted(local.getProperty("electron.url", "http://10.0.2.2:8080")))
        buildConfigField("String", "API_KEY", quoted(local.getProperty("electron.key", "")))
    }

    buildFeatures { buildConfig = true }

    buildTypes {
        release {
            isMinifyEnabled = false
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

kotlin {
    compilerOptions { jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17) }
}

dependencies {
    // la Car App Library : gabarits de la catégorie recharge, et lecture de la voiture sous Android Automotive
    implementation("androidx.car.app:app-automotive:1.7.0")
}
