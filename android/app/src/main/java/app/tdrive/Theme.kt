package app.tdrive

import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Audiotrack
import androidx.compose.material.icons.filled.Description
import androidx.compose.material.icons.filled.Folder
import androidx.compose.material.icons.filled.FolderZip
import androidx.compose.material.icons.filled.Image
import androidx.compose.material.icons.filled.InsertDriveFile
import androidx.compose.material.icons.filled.Movie
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Date
import java.util.Locale

val Bg = Color(0xFF131314)
val Surface1 = Color(0xFF1E1F20)
val Surface2 = Color(0xFF282A2C)
val Surface3 = Color(0xFF333537)
val Stroke = Color(0xFF444746)
val Accent = Color(0xFFA8C7FA)
val AccentHi = Color(0xFFA8C7FA)
val OnAccent = Color(0xFF062E6F)
val AccentContainer = Color(0xFF004A77)
val OnAccentContainer = Color(0xFFC2E7FF)
val Text1 = Color(0xFFE3E3E3)
val Text2 = Color(0xFFC4C7C5)
val Text3 = Color(0xFF8E918F)
val Danger = Color(0xFFFFB4AB)
val Success = Color(0xFF6DD58C)
val Star = Color(0xFFFDD663)

private val AppTypography = Typography(
    headlineSmall = TextStyle(fontSize = 24.sp, lineHeight = 32.sp, fontWeight = FontWeight.Normal),
    titleLarge = TextStyle(fontSize = 22.sp, lineHeight = 28.sp, fontWeight = FontWeight.Normal),
    titleMedium = TextStyle(fontSize = 16.sp, lineHeight = 24.sp, fontWeight = FontWeight.Medium, letterSpacing = 0.15.sp),
    titleSmall = TextStyle(fontSize = 14.sp, lineHeight = 20.sp, fontWeight = FontWeight.Medium, letterSpacing = 0.1.sp),
    bodyLarge = TextStyle(fontSize = 16.sp, lineHeight = 24.sp, letterSpacing = 0.5.sp),
    bodyMedium = TextStyle(fontSize = 14.sp, lineHeight = 20.sp, letterSpacing = 0.25.sp),
    bodySmall = TextStyle(fontSize = 12.sp, lineHeight = 16.sp, letterSpacing = 0.4.sp),
    labelLarge = TextStyle(fontSize = 14.sp, lineHeight = 20.sp, fontWeight = FontWeight.Medium, letterSpacing = 0.1.sp),
    labelMedium = TextStyle(fontSize = 12.sp, lineHeight = 16.sp, fontWeight = FontWeight.Medium, letterSpacing = 0.5.sp),
)

@Composable
fun TDriveTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = darkColorScheme(
            primary = Accent,
            onPrimary = OnAccent,
            primaryContainer = AccentContainer,
            onPrimaryContainer = OnAccentContainer,
            secondaryContainer = AccentContainer,
            onSecondaryContainer = OnAccentContainer,
            background = Bg,
            onBackground = Text1,
            surface = Bg,
            onSurface = Text1,
            surfaceVariant = Surface2,
            onSurfaceVariant = Text2,
            surfaceContainerLowest = Color(0xFF0E0E0F),
            surfaceContainerLow = Color(0xFF1B1B1C),
            surfaceContainer = Surface1,
            surfaceContainerHigh = Surface2,
            surfaceContainerHighest = Surface3,
            outline = Text3,
            outlineVariant = Stroke,
            error = Danger,
        ),
        typography = AppTypography,
        content = content,
    )
}

val CATEGORIES = listOf(
    Triple("photos", "Photos", Icons.Filled.Image),
    Triple("videos", "Videos", Icons.Filled.Movie),
    Triple("music", "Music", Icons.Filled.Audiotrack),
    Triple("documents", "Documents", Icons.Filled.Description),
    Triple("archives", "Archives", Icons.Filled.FolderZip),
)

fun kindIcon(kind: String): ImageVector = when (kind) {
    "folder" -> Icons.Filled.Folder
    "photos" -> Icons.Filled.Image
    "videos" -> Icons.Filled.Movie
    "music" -> Icons.Filled.Audiotrack
    "documents" -> Icons.Filled.Description
    "archives" -> Icons.Filled.FolderZip
    else -> Icons.Filled.InsertDriveFile
}

fun kindColor(kind: String): Color = when (kind) {
    "folder" -> Text2
    "photos", "videos" -> Color(0xFFF28B82)
    "music" -> Color(0xFFC58AF9)
    "documents" -> Color(0xFF8AB4F8)
    else -> Color(0xFFA8ADB3)
}

private val AVATAR_COLORS = listOf(Color(0xFF7CACF8), Color(0xFF81C995), Color(0xFFF28B82), Color(0xFFFDD663), Color(0xFFC58AF9))

fun avatarColor(name: String): Color = AVATAR_COLORS[(name.hashCode() and 0x7fffffff) % AVATAR_COLORS.size]

fun initials(name: String): String =
    name.split(" ").filter { it.isNotBlank() }.take(2).joinToString("") { it.first().uppercase() }.ifBlank { "T" }

fun humanSize(bytes: Long): String {
    var size = bytes.toDouble()
    for (unit in listOf("B", "KB", "MB", "GB", "TB")) {
        if (size < 1024 || unit == "TB") {
            return if (unit == "B") "${size.toLong()} B" else String.format(Locale.US, "%.1f %s", size, unit)
        }
        size /= 1024
    }
    return String.format(Locale.US, "%.1f PB", size)
}

fun humanDate(seconds: Double): String =
    SimpleDateFormat("MMM d, yyyy", Locale.getDefault()).format(Date((seconds * 1000).toLong()))

fun friendlyDate(seconds: Double): String {
    val then = Calendar.getInstance().apply { timeInMillis = (seconds * 1000).toLong() }
    val now = Calendar.getInstance()
    val sameYear = then.get(Calendar.YEAR) == now.get(Calendar.YEAR)
    val dayDiff = now.get(Calendar.DAY_OF_YEAR) - then.get(Calendar.DAY_OF_YEAR)
    return when {
        sameYear && dayDiff == 0 -> "Today, " + SimpleDateFormat("HH:mm", Locale.getDefault()).format(then.time)
        sameYear && dayDiff == 1 -> "Yesterday"
        sameYear -> SimpleDateFormat("MMM d", Locale.getDefault()).format(then.time)
        else -> SimpleDateFormat("MMM d, yyyy", Locale.getDefault()).format(then.time)
    }
}

fun isImage(item: Item) = item.kind == "photos" || item.mime.startsWith("image/")
fun isMedia(item: Item) = item.kind == "videos" || item.kind == "music" ||
    item.mime.startsWith("video/") || item.mime.startsWith("audio/")
