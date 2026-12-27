package app.tdrive

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Shader
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.text.input.KeyboardType
import com.github.takahirom.roborazzi.captureRoboImage
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.ByteArrayOutputStream

@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(application = android.app.Application::class, sdk = [34], qualifiers = "w411dp-h891dp-xxhdpi")
class ScreenshotTest {
    @get:Rule
    val rule = createComposeRule()

    private val now = System.currentTimeMillis() / 1000.0
    private val day = 86400.0

    private fun file(id: Int, name: String, kind: String, size: Long, ago: Double, mime: String = "", starred: Boolean = false, location: String? = null) =
        Item(id, name, size, false, now - ago, mime, kind, starred, false, location)

    private fun folder(id: Int, name: String) = Item(id, name, 0, true, now - 3 * day, "", "folder", false, false, null)

    private val rootItems = listOf(
        folder(10, "Camera uploads"),
        folder(11, "Projects"),
        folder(12, "School"),
        file(20, "Thesis final draft.pdf", "documents", 2_480_000, 3600.0, "application/pdf", starred = true),
        file(21, "IMG_20261201_183022.jpg", "photos", 4_100_000, day, "image/jpeg"),
        file(22, "Lecture 12 recording.mp4", "videos", 812_000_000, 2 * day, "video/mp4"),
        file(23, "Budget 2027.xlsx", "documents", 64_000, 9 * day, "application/vnd.ms-excel"),
        file(24, "backup-photos.zip", "archives", 3_900_000_000, 40 * day, "application/zip"),
        file(25, "Afrobeats mix.mp3", "music", 9_400_000, 60 * day, "audio/mpeg"),
    )

    private val photos = (0 until 15).map { file(100 + it, "IMG_$it.jpg", "photos", 3_000_000, it * day, "image/jpeg") }

    private val usage = Usage(
        5_400_000_000, 412,
        mapOf("photos" to (230 to 1_100_000_000L), "videos" to (18 to 3_200_000_000L), "music" to (40 to 380_000_000L), "documents" to (110 to 90_000_000L), "archives" to (14 to 600_000_000L)),
    )

    private fun fakeImage(id: Int): ByteArray {
        val bmp = Bitmap.createBitmap(240, 240, Bitmap.Config.ARGB_8888)
        val palettes = listOf(0xFF3E6D8E to 0xFFE8B86D, 0xFF2F5D50 to 0xFFA7C957, 0xFF6B4E71 to 0xFFF2A07B, 0xFF1D3557 to 0xFF89C2D9, 0xFF7F5539 to 0xFFDDB892)
        val (a, b) = palettes[id % palettes.size]
        val paint = Paint().apply { shader = LinearGradient(0f, 0f, 240f, 240f, a.toInt(), b.toInt(), Shader.TileMode.CLAMP) }
        Canvas(bmp).drawRect(0f, 0f, 240f, 240f, paint)
        val out = ByteArrayOutputStream()
        bmp.compress(Bitmap.CompressFormat.JPEG, 90, out)
        return out.toByteArray()
    }

    private fun shoot(name: String, content: @Composable () -> Unit) {
        rule.setContent {
            TDriveTheme {
                CompositionLocalProvider(LocalThumbLoader provides { id -> fakeImage(id) }) {
                    Surface(Modifier.fillMaxSize(), color = Bg) { Box(Modifier.fillMaxSize()) { content() } }
                }
            }
        }
        rule.waitForIdle()
        rule.onRoot().captureRoboImage("screenshots/$name.png")
    }

    @Test fun homeList() = shoot("01_home_list") {
        HomeContent(HomeState(items = rootItems, usage = usage, accountName = "Kwame Mensah"), HomeActions())
    }

    @Test fun homeGrid() = shoot("02_home_grid") {
        HomeContent(HomeState(items = rootItems, usage = usage, grid = true, accountName = "Kwame Mensah"), HomeActions())
    }

    @Test fun photos() = shoot("03_photos") {
        val gallery = photos.mapIndexed { i, p -> p.copy(modified = now - (i / 4) * day - 3600, kind = if (i % 5 == 3) "videos" else "photos") }
        HomeContent(HomeState(tab = "photos", title = "Photos", atRoot = false, items = gallery, accountName = "Kwame Mensah"), HomeActions())
    }

    @Test fun menu() = shoot("04_menu") {
        HomeContent(
            HomeState(
                tab = "menu", title = "Menu", atRoot = false, usage = usage, accountName = "Kwame Mensah",
                menu = MenuInfo("Kwame Mensah", "+233 24 000 0000  ·  @kwame", usage, BackupStatus(true, setOf("1"), true, false, 12, 540), null, 0, true),
            ),
            HomeActions(),
        )
    }

    @Test fun backupSettings() = shoot("09_backup") {
        BackupScreen(
            BackupStatus(true, setOf("cam", "shots"), true, true, 12, 540),
            listOf(Album("cam", "Camera", 412, null), Album("shots", "Screenshots", 96, null), Album("wa", "WhatsApp Images", 1310, null), Album("dl", "Download", 44, null)),
            true, {}, {}, {}, { _, _ -> }, {}, {}, {},
        )
    }

    @Test fun transfers() = shoot("10_transfers") {
        val u = android.net.Uri.EMPTY
        TransfersScreen(
            listOf(
                UploadTask(1, u, "IMG-20250218-WA0191.jpg", 37_500, state = "uploading", progress = 0.6f),
                UploadTask(2, u, "VID_20261201_101500.mp4", 48_000_000, state = "uploading", progress = 0.18f),
                UploadTask(3, u, "IMG-20250224-WA0089.jpg", 134_700),
                UploadTask(4, u, "IMG-20250219-WA0012.jpg", 73_900),
                UploadTask(5, u, "Scan 12.pdf", 640_900, state = "failed", error = "Timed out connecting to Telegram"),
                UploadTask(6, u, "IMG-20250303-WA0109.jpg", 291_300, state = "done", progress = 1f),
            ),
            {}, {}, {},
        )
    }

    @Test fun emptyFolder() = shoot("05_empty") {
        HomeContent(
            HomeState(title = "School", canGoBack = true, atRoot = false, path = listOf(Crumb(1, "My Drive"), Crumb(12, "School")), accountName = "Kwame Mensah"),
            HomeActions(),
        )
    }

    @Test fun recentWithTransfer() = shoot("06_recent_transfer") {
        HomeContent(
            HomeState(
                tab = "recent", title = "Recent", atRoot = false,
                items = rootItems.filter { !it.dir }.map { it.copy(location = "My Drive") },
                transfer = Transfer("Uploading Lecture 13 recording.mp4", 52_400_000, 124_800_000, 1_350_000, true), accountName = "Kwame Mensah",
            ),
            HomeActions(),
        )
    }

    @Test fun signIn() = shoot("07_sign_in") {
        Form(title = "Sign in with Telegram", subtitle = "Your files live in your own Telegram, encrypted before they leave your devices.",
            button = "Send code", step = 0, steps = 3, onSubmit = {}) {
            Field("+233 24 000 0000", {}, "Phone number", type = KeyboardType.Phone)
        }
    }

    @Test fun relaySetup() = shoot("11_relay") {
        RelaySetupContent(RelayInfo("https://tdrive-relay.example.workers.dev", "example-key", ""), {}, false, null, {}) {}
    }

    @Test fun apiKey() = shoot("12_api_key") { ApiForm {} }

    @Test fun unlock() = shoot("08_unlock") {
        Form(title = "Connect your TDrive", subtitle = "Enter the TDrive encryption password you use on your computer. Your file list is restored from the encrypted backup in your Saved Messages.",
            button = "Restore my files", error = "Wrong password", onSubmit = {}, secondary = "Create new drive" to {}) {
            Field("secret", {}, "TDrive password", password = true)
        }
    }
}
