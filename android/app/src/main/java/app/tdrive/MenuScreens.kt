package app.tdrive

import android.graphics.Bitmap
import android.net.Uri
import android.os.Build
import android.util.Size
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.Logout
import androidx.compose.material.icons.filled.AddLink
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.filled.ChevronRight
import androidx.compose.material.icons.filled.Link
import androidx.compose.material.icons.filled.CreateNewFolder
import androidx.compose.material.icons.filled.DriveFolderUpload
import androidx.compose.material.icons.filled.ErrorOutline
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.UploadFile
import androidx.compose.material.icons.outlined.BatteryChargingFull
import androidx.compose.material.icons.outlined.Bolt
import androidx.compose.material.icons.outlined.CloudUpload
import androidx.compose.material.icons.outlined.PhotoLibrary
import androidx.compose.material.icons.outlined.StarBorder
import androidx.compose.material.icons.outlined.Sync
import androidx.compose.material.icons.outlined.SwapVert
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CheckboxDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Date
import java.util.Locale

data class MenuInfo(
    val name: String = "",
    val details: String = "",
    val usage: Usage? = null,
    val backup: BackupStatus? = null,
    val queue: QueueSummary? = null,
    val failed: Int = 0,
    val fastEncryption: Boolean? = null,
)

class MenuActions(
    val onBackup: () -> Unit = {},
    val onGoogle: () -> Unit = {},
    val onTransfers: () -> Unit = {},
    val onStarred: () -> Unit = {},
    val onLinks: () -> Unit = {},
    val onRelay: () -> Unit = {},
    val onSync: () -> Unit = {},
    val onBattery: () -> Unit = {},
    val onSignOut: () -> Unit = {},
)

@Composable
private fun Group(content: @Composable () -> Unit) {
    Column(Modifier.padding(horizontal = 16.dp, vertical = 6.dp).fillMaxWidth().clip(RoundedCornerShape(20.dp)).background(Surface1)) {
        content()
    }
}

@Composable
private fun MenuRow(icon: ImageVector, title: String, subtitle: String? = null, tint: Color = Accent, danger: Boolean = false,
                    trailing: (@Composable () -> Unit)? = null, onClick: () -> Unit) {
    Row(Modifier.fillMaxWidth().clickable(onClick = onClick).padding(horizontal = 16.dp, vertical = 14.dp), verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.size(40.dp).clip(CircleShape).background(if (danger) Danger.copy(alpha = 0.12f) else Surface3), contentAlignment = Alignment.Center) {
            Icon(icon, null, tint = if (danger) Danger else tint, modifier = Modifier.size(22.dp))
        }
        Spacer(Modifier.width(16.dp))
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.bodyLarge, color = if (danger) Danger else Text1)
            if (subtitle != null) Text(subtitle, style = MaterialTheme.typography.bodyMedium, color = Text2, maxLines = 2, overflow = TextOverflow.Ellipsis)
        }
        if (trailing != null) trailing() else if (!danger) Icon(Icons.Filled.ChevronRight, null, tint = Text3)
    }
}

@Composable
fun MenuContent(info: MenuInfo, actions: MenuActions) {
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(bottom = 24.dp)) {
        Row(Modifier.padding(horizontal = 24.dp, vertical = 12.dp), verticalAlignment = Alignment.CenterVertically) {
            Box(Modifier.size(56.dp).clip(CircleShape).background(avatarColor(info.name)), contentAlignment = Alignment.Center) {
                Text(initials(info.name), style = MaterialTheme.typography.headlineSmall, color = Color(0xFF1F1F1F))
            }
            Spacer(Modifier.width(16.dp))
            Column {
                Text(info.name.ifBlank { "Your account" }, style = MaterialTheme.typography.titleLarge, color = Text1)
                if (info.details.isNotBlank()) Text(info.details, style = MaterialTheme.typography.bodyMedium, color = Text2)
            }
        }
        info.usage?.let { u ->
            Column(Modifier.padding(horizontal = 16.dp, vertical = 6.dp).fillMaxWidth().clip(RoundedCornerShape(20.dp)).background(Surface1).padding(20.dp)) {
                Text("Storage", style = MaterialTheme.typography.titleSmall, color = Text2)
                Spacer(Modifier.height(4.dp))
                Text("${humanSize(u.used)} used", style = MaterialTheme.typography.headlineSmall, color = Text1)
                Spacer(Modifier.height(12.dp))
                val total = u.used.coerceAtLeast(1).toFloat()
                Row(Modifier.fillMaxWidth().height(8.dp).clip(RoundedCornerShape(4.dp)).background(Surface3)) {
                    listOf("photos", "videos", "music", "documents", "archives").forEach { k ->
                        val share = (u.categories[k]?.second ?: 0L) / total
                        if (share > 0.005f) Box(Modifier.weight(share).fillMaxSize().background(kindColor(k)))
                    }
                    val rest = 1f - listOf("photos", "videos", "music", "documents", "archives").sumOf { ((u.categories[it]?.second ?: 0L) / total).toDouble() }.toFloat()
                    if (rest > 0.005f) Box(Modifier.weight(rest).fillMaxSize())
                }
                Spacer(Modifier.height(12.dp))
                Text("${u.files} files  ·  no storage limit", style = MaterialTheme.typography.bodyMedium, color = Text2)
            }
        }
        Group {
            val b = info.backup
            MenuRow(Icons.Outlined.PhotoLibrary, "Phone backup", when {
                b == null || !b.enabled -> "Off. Back up photos and videos automatically"
                b.left > 0 -> "On  ·  ${b.left} waiting"
                else -> "On  ·  up to date"
            }, onClick = actions.onBackup)
            val q = info.queue
            MenuRow(Icons.Outlined.SwapVert, "Transfers", when {
                q != null -> "${q.active + q.waiting} uploading"
                info.failed > 0 -> "${info.failed} failed"
                else -> "Nothing in progress"
            }, onClick = actions.onTransfers)
            MenuRow(Icons.Filled.AddLink, "Import from a link", "Google Drive, OneDrive or iCloud", onClick = actions.onGoogle)
            MenuRow(Icons.Outlined.StarBorder, "Starred", "Files you starred on your computer", onClick = actions.onStarred)
            MenuRow(Icons.Filled.Link, "Active shared links", "View, copy, or turn off shared links", onClick = actions.onLinks)
            MenuRow(Icons.Outlined.CloudUpload, "Sharing setup", "Your Cloudflare relay for shared links", onClick = actions.onRelay)
        }
        Group {
            MenuRow(Icons.Outlined.Sync, "Sync with computer", "Get the latest changes from TDrive on your PC", onClick = actions.onSync)
            MenuRow(Icons.Outlined.BatteryChargingFull, "Run in background", "Let backups continue while TDrive is closed", onClick = actions.onBattery)
            info.fastEncryption?.let { on ->
                MenuRow(Icons.Outlined.Bolt, "Transfer speed", if (on) "Fast encryption is on" else "Fast encryption is off, transfers are slow",
                    tint = if (on) Success else Danger, trailing = {}, onClick = {})
            }
        }
        Group { MenuRow(Icons.AutoMirrored.Filled.Logout, "Sign out", danger = true, onClick = actions.onSignOut) }
    }
}

@Composable
fun SubpageTopBar(title: String, onBack: () -> Unit, actions: @Composable () -> Unit = {}) {
    Row(Modifier.fillMaxWidth().height(64.dp).padding(horizontal = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back", tint = Text1) }
        Spacer(Modifier.width(4.dp))
        Text(title, style = MaterialTheme.typography.titleLarge, color = Text1, modifier = Modifier.weight(1f))
        actions()
    }
}

@Composable
private fun SwitchRow(title: String, subtitle: String?, checked: Boolean, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth().clickable { onChange(!checked) }.padding(horizontal = 20.dp, vertical = 14.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.bodyLarge, color = Text1)
            if (subtitle != null) Text(subtitle, style = MaterialTheme.typography.bodyMedium, color = Text2)
        }
        Spacer(Modifier.width(16.dp))
        Switch(
            checked = checked, onCheckedChange = onChange,
            colors = SwitchDefaults.colors(checkedThumbColor = OnAccent, checkedTrackColor = Accent, uncheckedTrackColor = Surface3, uncheckedBorderColor = Text3, uncheckedThumbColor = Text3),
        )
    }
}

val LocalAlbumCover = androidx.compose.runtime.staticCompositionLocalOf<suspend (Uri) -> ImageBitmap?> { { null } }

@Composable
fun rememberAlbumCoverLoader(): suspend (Uri) -> ImageBitmap? {
    val context = LocalContext.current
    return remember {
        val loader: suspend (Uri) -> ImageBitmap? = { uri: Uri ->
            withContext(Dispatchers.IO) {
                try {
                    val bmp: Bitmap? = if (Build.VERSION.SDK_INT >= 29) context.contentResolver.loadThumbnail(uri, Size(160, 160), null)
                    else context.contentResolver.openInputStream(uri)?.use {
                        android.graphics.BitmapFactory.decodeStream(it, null, android.graphics.BitmapFactory.Options().apply { inSampleSize = 8 })
                    }
                    bmp?.asImageBitmap()
                } catch (e: Exception) {
                    null
                }
            }
        }
        loader
    }
}

@Composable
private fun AlbumCover(uri: Uri?) {
    val loader = LocalAlbumCover.current
    var bmp by remember(uri) { mutableStateOf<ImageBitmap?>(null) }
    LaunchedEffect(uri) { bmp = uri?.let { loader(it) } }
    Box(Modifier.size(48.dp).clip(RoundedCornerShape(10.dp)).background(Surface3), contentAlignment = Alignment.Center) {
        val b = bmp
        if (b != null) Image(b, null, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
        else Icon(Icons.Outlined.PhotoLibrary, null, tint = Text3, modifier = Modifier.size(22.dp))
    }
}

@Composable
fun BackupScreen(
    status: BackupStatus,
    albums: List<Album>,
    hasPermission: Boolean,
    onBack: () -> Unit,
    onAllow: () -> Unit,
    onEnabled: (Boolean) -> Unit,
    onAlbum: (String, Boolean) -> Unit,
    onVideos: (Boolean) -> Unit,
    onWifi: (Boolean) -> Unit,
    onBackUpNow: () -> Unit,
    onRestore: () -> Unit = {},
) {
    Column(Modifier.fillMaxSize().background(Bg)) {
        SubpageTopBar("Phone backup", onBack)
        LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 32.dp)) {
            item {
                Column(Modifier.padding(horizontal = 16.dp, vertical = 8.dp).fillMaxWidth().clip(RoundedCornerShape(20.dp)).background(Surface1).padding(20.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Icon(
                            if (status.enabled && status.left == 0) Icons.Filled.CheckCircle else Icons.Outlined.CloudUpload, null,
                            tint = if (status.enabled) Accent else Text3, modifier = Modifier.size(28.dp),
                        )
                        Spacer(Modifier.width(16.dp))
                        Column(Modifier.weight(1f)) {
                            Text(
                                when {
                                    !status.enabled -> "Backup is off"
                                    status.left > 0 -> "Backing up ${status.left} item${if (status.left == 1) "" else "s"}"
                                    else -> "Everything is backed up"
                                },
                                style = MaterialTheme.typography.titleMedium, color = Text1,
                            )
                            Text("${status.backedUp} backed up to My Drive / Phone backup", style = MaterialTheme.typography.bodyMedium, color = Text2)
                        }
                    }
                    if (status.enabled) {
                        Spacer(Modifier.height(12.dp))
                        TextButton(onClick = onBackUpNow, contentPadding = PaddingValues(horizontal = 0.dp)) { Text("Check for new photos now") }
                    }
                }
            }
            if (hasPermission) item {
                Column(Modifier.padding(horizontal = 16.dp, vertical = 8.dp).fillMaxWidth().clip(RoundedCornerShape(20.dp)).background(Surface1).padding(20.dp)) {
                    Text("Restore photos to this phone", style = MaterialTheme.typography.titleMedium, color = Text1)
                    Spacer(Modifier.height(4.dp))
                    Text("Puts photos and videos from My Drive / Phone backup back in your gallery. Ones already on this phone are skipped.",
                        style = MaterialTheme.typography.bodyMedium, color = Text2)
                    if (status.restoring && status.restoreTotal > 0) {
                        Spacer(Modifier.height(12.dp))
                        LinearProgressIndicator(
                            progress = { status.restoreDone.toFloat() / status.restoreTotal },
                            modifier = Modifier.fillMaxWidth().height(6.dp).clip(RoundedCornerShape(3.dp)),
                            color = Accent, trackColor = Surface3,
                        )
                        Spacer(Modifier.height(6.dp))
                        Text("${status.restoreDone} of ${status.restoreTotal}", style = MaterialTheme.typography.bodySmall, color = Text2)
                    }
                    if (status.restoreNote.isNotEmpty()) {
                        Spacer(Modifier.height(8.dp))
                        Text(status.restoreNote, style = MaterialTheme.typography.bodySmall, color = Text2, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    }
                    Spacer(Modifier.height(12.dp))
                    Button(onClick = onRestore, enabled = !status.restoring,
                        colors = ButtonDefaults.buttonColors(containerColor = Accent, contentColor = OnAccent)) {
                        Text(if (status.restoring) "Restoring..." else "Restore photos")
                    }
                }
            }
            if (!hasPermission) {
                item {
                    Column(Modifier.padding(horizontal = 16.dp, vertical = 8.dp).fillMaxWidth().clip(RoundedCornerShape(20.dp)).background(Surface1).padding(20.dp)) {
                        Text("Allow access to photos and videos", style = MaterialTheme.typography.titleMedium, color = Text1)
                        Spacer(Modifier.height(4.dp))
                        Text("TDrive needs this to find the photos you choose to back up. They are encrypted before upload.",
                            style = MaterialTheme.typography.bodyMedium, color = Text2)
                        Spacer(Modifier.height(16.dp))
                        Button(onClick = onAllow, colors = ButtonDefaults.buttonColors(containerColor = Accent, contentColor = OnAccent)) { Text("Allow access") }
                    }
                }
            } else {
                item { SwitchRow("Back up photos and videos", "New items upload automatically", status.enabled, onEnabled) }
                item { SwitchRow("Include videos", null, status.videos, onVideos) }
                item { SwitchRow("Only on Wi-Fi", "Saves mobile data", status.wifiOnly, onWifi) }
                item { HorizontalDivider(color = Stroke, modifier = Modifier.padding(vertical = 8.dp)) }
                item { Text("Albums to back up", style = MaterialTheme.typography.titleSmall, color = Accent, modifier = Modifier.padding(horizontal = 20.dp, vertical = 8.dp)) }
                if (albums.isEmpty()) item {
                    Text("No photo albums found on this phone", style = MaterialTheme.typography.bodyMedium, color = Text2, modifier = Modifier.padding(horizontal = 20.dp, vertical = 8.dp))
                }
                items(albums, key = { it.id }) { a ->
                    val on = a.id in status.albums
                    Row(Modifier.fillMaxWidth().clickable { onAlbum(a.id, !on) }.padding(horizontal = 20.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                        AlbumCover(a.coverUri)
                        Spacer(Modifier.width(16.dp))
                        Column(Modifier.weight(1f)) {
                            Text(a.name, style = MaterialTheme.typography.bodyLarge, color = Text1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            Text("${a.count} item${if (a.count == 1) "" else "s"}", style = MaterialTheme.typography.bodyMedium, color = Text2)
                        }
                        Checkbox(checked = on, onCheckedChange = { onAlbum(a.id, it) },
                            colors = CheckboxDefaults.colors(checkedColor = Accent, checkmarkColor = OnAccent, uncheckedColor = Text3))
                    }
                }
            }
        }
    }
}

@Composable
fun TransfersScreen(tasks: List<UploadTask>, onBack: () -> Unit, onRetry: () -> Unit, onClear: () -> Unit) {
    Column(Modifier.fillMaxSize().background(Bg)) {
        SubpageTopBar("Transfers", onBack) {
            if (tasks.any { it.state == "failed" }) TextButton(onClick = onRetry) { Text("Retry failed") }
            if (tasks.any { it.state == "done" || it.state == "failed" }) TextButton(onClick = onClear) { Text("Clear") }
        }
        if (tasks.isEmpty()) {
            Column(Modifier.fillMaxWidth().padding(top = 120.dp, start = 48.dp, end = 48.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                Icon(Icons.Outlined.SwapVert, null, tint = Text3, modifier = Modifier.size(56.dp))
                Spacer(Modifier.height(16.dp))
                Text("No transfers", style = MaterialTheme.typography.titleMedium, color = Text1)
                Text("Uploads from this phone appear here", style = MaterialTheme.typography.bodyMedium, color = Text2)
            }
            return
        }
        val order = mapOf("uploading" to 0, "waiting" to 1, "failed" to 2, "done" to 3)
        LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 32.dp)) {
            items(tasks.sortedBy { order[it.state] ?: 4 }, key = { it.id }) { t ->
                val kind = kindForName(t.name)
                Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                    KindBadge(kind, 40)
                    Spacer(Modifier.width(16.dp))
                    Column(Modifier.weight(1f)) {
                        Text(t.name, style = MaterialTheme.typography.bodyLarge, color = Text1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Text(
                            when (t.state) {
                                "uploading" -> progressLine(t.doneBytes, t.size, t.speed)
                                "waiting" -> "${humanSize(t.size)}  ·  Waiting"
                                "failed" -> t.error.ifBlank { "Failed" }
                                else -> "${humanSize(t.size)}  ·  Uploaded"
                            },
                            style = MaterialTheme.typography.bodyMedium, color = if (t.state == "failed") Danger else Text2,
                            maxLines = 1, overflow = TextOverflow.Ellipsis,
                        )
                        if (t.state == "uploading") {
                            Spacer(Modifier.height(6.dp))
                            LinearProgressIndicator(progress = { t.progress }, color = Accent, trackColor = Surface3, modifier = Modifier.fillMaxWidth().height(3.dp).clip(RoundedCornerShape(2.dp)))
                        }
                    }
                    Spacer(Modifier.width(12.dp))
                    when (t.state) {
                        "done" -> Icon(Icons.Filled.CheckCircle, "Uploaded", tint = Success, modifier = Modifier.size(20.dp))
                        "failed" -> Icon(Icons.Filled.ErrorOutline, "Failed", tint = Danger, modifier = Modifier.size(20.dp))
                        else -> {}
                    }
                }
            }
        }
    }
}

fun kindForName(name: String): String {
    val n = name.lowercase()
    return when {
        listOf(".jpg", ".jpeg", ".png", ".webp", ".heic", ".gif").any { n.endsWith(it) } -> "photos"
        listOf(".mp4", ".mkv", ".mov", ".webm", ".3gp", ".avi").any { n.endsWith(it) } -> "videos"
        listOf(".mp3", ".m4a", ".wav", ".flac", ".ogg", ".aac", ".opus").any { n.endsWith(it) } -> "music"
        listOf(".zip", ".rar", ".7z", ".tar", ".gz").any { n.endsWith(it) } -> "archives"
        listOf(".pdf", ".doc", ".docx", ".txt", ".xls", ".xlsx", ".ppt", ".pptx").any { n.endsWith(it) } -> "documents"
        else -> "file"
    }
}

private fun dayLabel(seconds: Double): String {
    val then = Calendar.getInstance().apply { timeInMillis = (seconds * 1000).toLong() }
    val now = Calendar.getInstance()
    val sameYear = then.get(Calendar.YEAR) == now.get(Calendar.YEAR)
    val diff = now.get(Calendar.DAY_OF_YEAR) - then.get(Calendar.DAY_OF_YEAR)
    return when {
        sameYear && diff == 0 -> "Today"
        sameYear && diff == 1 -> "Yesterday"
        sameYear -> SimpleDateFormat("EEE, d MMM", Locale.getDefault()).format(then.time)
        else -> SimpleDateFormat("d MMM yyyy", Locale.getDefault()).format(Date((seconds * 1000).toLong()))
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
fun GalleryGrid(items: List<Item>, loadedOnce: Boolean, onOpen: (Item) -> Unit, onMore: (Item) -> Unit) {
    if (items.isEmpty()) {
        if (loadedOnce) Column(Modifier.fillMaxWidth().padding(top = 96.dp, start = 48.dp, end = 48.dp), horizontalAlignment = Alignment.CenterHorizontally) {
            Icon(Icons.Outlined.PhotoLibrary, null, tint = Text3, modifier = Modifier.size(56.dp))
            Spacer(Modifier.height(16.dp))
            Text("No photos yet", style = MaterialTheme.typography.titleMedium, color = Text1)
            Spacer(Modifier.height(4.dp))
            Text("Turn on Phone backup in Menu to upload your camera roll", style = MaterialTheme.typography.bodyMedium, color = Text2,
                textAlign = androidx.compose.ui.text.style.TextAlign.Center)
        }
        return
    }
    val groups = remember(items) { items.groupBy { dayLabel(it.modified) }.toList() }
    LazyVerticalGrid(
        columns = GridCells.Adaptive(108.dp),
        horizontalArrangement = Arrangement.spacedBy(2.dp),
        verticalArrangement = Arrangement.spacedBy(2.dp),
        contentPadding = PaddingValues(bottom = 96.dp),
        modifier = Modifier.fillMaxSize(),
    ) {
        groups.forEach { (label, list) ->
            item(span = { GridItemSpan(maxLineSpan) }, key = "h-$label") {
                Text(label, style = MaterialTheme.typography.titleSmall, color = Text1, modifier = Modifier.padding(start = 16.dp, top = 20.dp, bottom = 10.dp))
            }
            items(list, key = { it.id }) { item ->
                Box(
                    Modifier.aspectRatio(1f).background(Surface1)
                        .combinedClickable(onClick = { onOpen(item) }, onLongClick = { onMore(item) }),
                    contentAlignment = Alignment.Center,
                ) {
                    Thumb(item, 32)
                    if (item.kind == "videos") {
                        Box(Modifier.align(Alignment.BottomStart).padding(6.dp).size(22.dp).clip(CircleShape).background(Color(0x99000000)), contentAlignment = Alignment.Center) {
                            Icon(Icons.Filled.PlayArrow, "Video", tint = Color.White, modifier = Modifier.size(16.dp))
                        }
                    }
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun NewSheet(onDismiss: () -> Unit, onFiles: () -> Unit, onFolderUpload: () -> Unit, onNewFolder: () -> Unit, onDriveLink: () -> Unit = {}) {
    ModalBottomSheet(onDismissRequest = onDismiss, containerColor = Surface1) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp).padding(bottom = 32.dp), horizontalArrangement = Arrangement.SpaceEvenly) {
            listOf(
                Triple(Icons.Filled.CreateNewFolder, "Folder", onNewFolder),
                Triple(Icons.Filled.UploadFile, "Upload files", onFiles),
                Triple(Icons.Filled.DriveFolderUpload, "Upload folder", onFolderUpload),
                Triple(Icons.Filled.AddLink, "Import link", onDriveLink),
            ).forEach { (icon, label, action) ->
                Column(Modifier.clip(RoundedCornerShape(16.dp)).clickable(onClick = action).padding(12.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                    Box(Modifier.size(56.dp).clip(CircleShape).background(Surface3), contentAlignment = Alignment.Center) {
                        Icon(icon, null, tint = Accent)
                    }
                    Spacer(Modifier.height(8.dp))
                    Text(label, style = MaterialTheme.typography.labelLarge, color = Text1)
                }
            }
        }
    }
}

@Composable
fun NewFolderDialog(onDismiss: () -> Unit, onCreate: (String) -> Unit) {
    var name by remember { mutableStateOf("Untitled folder") }
    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = Surface2,
        title = { Text("New folder") },
        text = {
            OutlinedTextField(
                value = name, onValueChange = { name = it }, singleLine = true,
                colors = OutlinedTextFieldDefaults.colors(focusedBorderColor = Accent, unfocusedBorderColor = Text3, cursorColor = Accent),
                modifier = Modifier.fillMaxWidth(),
            )
        },
        confirmButton = { TextButton(onClick = { if (name.isNotBlank()) onCreate(name.trim()) }) { Text("Create") } },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } },
    )
}
