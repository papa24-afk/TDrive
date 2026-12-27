pluginManagement {
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}

dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        val local = file("localrepo")
        if (local.exists()) {
            maven {
                url = uri(local)
                content { includeGroup("androidx.compose.material") }
            }
        }
        google()
        mavenCentral()
    }
}

rootProject.name = "TDrive"
include(":app")
