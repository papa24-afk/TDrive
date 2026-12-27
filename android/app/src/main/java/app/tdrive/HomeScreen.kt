package app.tdrive

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.graphics.BitmapFactory
import android.net.Uri
import android.provider.OpenableColumns
import android.widget.Toast
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.horizontalScroll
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
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyGridItemSpanScope
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.Logout
import androidx.compose.material.icons.automirrored.filled.ViewList
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.ChevronRight
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Download
import androidx.compose.material.icons.filled.Folder
import androidx.compose.material.icons.filled.GridView
import androidx.compose.material.icons.filled.Link
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material.icons.filled.OpenInNew
import androidx.compose.material.icons.filled.Schedule
import androidx.compose.material.icons.filled.Share
import androidx.compose.material.icons.filled.Star
import androidx.compose.material.icons.filled.Sync
import androidx.compose.material.icons.filled.Upload
import androidx.compose.material.icons.filled.Menu
import androidx.compose.material.icons.filled.Photo
import androidx.compose.material.icons.outlined.Cloud
import androidx.compose.material.icons.outlined.Folder
import androidx.compose.material.icons.outlined.FolderOpen
import androidx.compose.material.icons.outlined.Lock
import androidx.compose.material.icons.outlined.Schedule
import androidx.compose.material.icons.outlined.Search
import androidx.compose.material.icons.outlined.StarBorder
import androidx.compose.material.icons.outlined.Visibility
import androidx.compose.material.icons.outlined.Menu
import androidx.compose.material.icons.outlined.Photo
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.FilterChip
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ExtendedFloatingActionButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.NavigationBarItemDefaults
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.layout.layout
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject

private const val ROOT = 1

data class Transfer(val label: String, val done: Long, val total: Long, val speed: Long, val upload: Boolean) {
    val fraction: Float get() = if (total > 0) (done.toFloat() / total).coerceIn(0f, 1f) else 0f
}

/** Thumbnails come from the engine in the app and from fakes in screenshot tests. */
val LocalThumbLoader = staticCompositionLocalOf<suspend (Int) -> ByteArray?> { { id -> Bridge.thumbnail(id) } }

data class HomeState(
    val tab: String = "files",
    val title: String = "My Drive",
    val canGoBack: Boolean = false,
    val atRoot: Boolean = true,
    val items: List<Item> = emptyList(),
    val path: List<Crumb> = emptyList(),
    val usage: Usage? = null,
    val category: String? = null,
    val searching: Boolean = false,
    val query: String = "",
    val grid: Boolean = false,
    val loading: Boolean = false,
    val refreshing: Boolean = false,
    val loadedOnce: Boolean = true,
    val transfer: Transfer? = null,
    val accountName: String = "",
    val menu: MenuInfo = MenuInfo(),
)

class HomeActions(
    val onBack: () -> Unit = {},
    val onTab: (String) -> Unit = {},
    val onSearchOpen: () -> Unit = {},
    val onQuery: (String) -> Unit = {},
    val onSearchClose: () -> Unit = {},
    val onToggleGrid: () -> Unit = {},
    val onRefresh: () -> Unit = {},
    val onOpen: (Item) -> Unit = {},
    val onMore: (Item) -> Unit = {},
    val onCategory: (String) -> Unit = {},
    val onCrumb: (Int) -> Unit = {},
    val onUpload: () -> Unit = {},
    val onAvatar: () -> Unit = {},
    val onTransfers: () -> Unit = {},
    val menu: MenuActions = MenuActions(),
)

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun HomeScreen(
    incomingUris: List<Uri> = emptyList(),
    onConsumedIncoming: () -> Unit = {},
    onSignedOut: () -> Unit,
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var tab by rememberSaveable { mutableStateOf("files") }
    var folderId by rememberSaveable { mutableIntStateOf(ROOT) }
    var page by remember { mutableStateOf<FolderPage?>(null) }
    var items by remember { mutableStateOf<List<Item>>(emptyList()) }
    var category by rememberSaveable { mutableStateOf<String?>(null) }
    var usage by remember { mutableStateOf<Usage?>(null) }
    var searching by remember { mutableStateOf(false) }
    var query by remember { mutableStateOf("") }
    var loading by remember { mutableStateOf(false) }
    var loadedOnce by remember { mutableStateOf(false) }
    var refreshing by remember { mutableStateOf(false) }
    var reload by remember { mutableIntStateOf(0) }
    var grid by rememberSaveable { mutableStateOf(false) }
    var preview by remember { mutableStateOf<Pair<List<Item>, Int>?>(null) }
    var sheet by remember { mutableStateOf<Item?>(null) }
    var shareTarget by remember { mutableStateOf<Item?>(null) }
    var showActiveLinks by remember { mutableStateOf(false) }
    var download by remember { mutableStateOf<Transfer?>(null) }
    var profile by remember { mutableStateOf<JSONObject?>(null) }
    var fast by remember { mutableStateOf<Boolean?>(null) }
    var subpage by rememberSaveable { mutableStateOf<String?>(null) }
    var newSheet by remember { mutableStateOf(false) }
    var newFolder by remember { mutableStateOf(false) }
    var confirmSignOut by remember { mutableStateOf(false) }
    var albums by remember { mutableStateOf<List<Album>>(emptyList()) }
    var permissionTick by remember { mutableIntStateOf(0) }
    val tasks by Uploader.tasks.collectAsState()
    val finished by Uploader.finished.collectAsState()
    val backup by PhoneBackup.status.collectAsState()

    fun toast(text: String) = Toast.makeText(context, text, Toast.LENGTH_SHORT).show()

    fun currentFolder(): Int = if (tab == "files" && !searching && category == null) folderId else ROOT

    fun currentPath(): String =
        if (tab == "files" && !searching && category == null) "/" + page?.path.orEmpty().drop(1).joinToString("/") { it.name } else "/"

    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris ->
        if (uris.isNotEmpty()) {
            Uploader.enqueueUris(context, uris, currentFolder())
            toast(if (uris.size == 1) "Uploading 1 file" else "Uploading ${uris.size} files")
        }
    }
    val treePicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { tree ->
        if (tree != null) {
            Uploader.enqueueTree(context, tree, currentPath()) { name, count ->
                reload++
                toast(if (count == 0) "Created folder $name" else "Uploading $count file${if (count == 1) "" else "s"} from $name")
            }
        }
    }
    val mediaPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
        permissionTick++
        if (PhoneBackup.hasPermission(context)) PhoneBackup.scan(context)
    }
    val notificationPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { }

    LaunchedEffect(Unit) {
        PhoneBackup.watch(context)
        if (android.os.Build.VERSION.SDK_INT >= 33 &&
            context.checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) != android.content.pm.PackageManager.PERMISSION_GRANTED
        ) notificationPermission.launch(android.Manifest.permission.POST_NOTIFICATIONS)
        profile = try { Bridge.account() } catch (_: Exception) { null }
    }
    LaunchedEffect(Unit) {
        try { if (Bridge.refresh()) reload++ } catch (_: Exception) { }
    }
    LaunchedEffect(Unit) { fast = try { Bridge.diagnostics().optBoolean("fast_encryption") } catch (_: Exception) { null } }
    LaunchedEffect(finished) { if (finished > 0) reload++ }
    LaunchedEffect(subpage, permissionTick) {
        if (subpage == "backup") albums = PhoneBackup.albums(context)
    }

    LaunchedEffect(incomingUris) {
        if (incomingUris.isNotEmpty()) {
            Uploader.enqueueUris(context, incomingUris.toList(), currentFolder())
            toast(if (incomingUris.size == 1) "Uploading 1 file" else "Uploading ${incomingUris.size} files")
            onConsumedIncoming()
        }
    }

    LaunchedEffect(tab, folderId, category, query, reload) {
        loading = true
        try {
            usage = Bridge.usage()
            items = when {
                query.isNotBlank() -> Bridge.search(query)
                category != null -> Bridge.listSection("cat:$category")
                tab == "files" -> Bridge.listFolder(folderId).also { page = it }.items
                tab == "photos" -> Bridge.listSection("gallery")
                tab == "recent" -> Bridge.listSection("recent")
                tab == "starred" -> Bridge.listSection("starred")
                else -> emptyList()
            }
        } catch (e: Exception) {
            toast(e.message ?: "Could not load")
        }
        loading = false
        loadedOnce = true
    }

    fun refresh() {
        scope.launch {
            refreshing = true
            try {
                toast(if (Bridge.refresh()) "Synced with your computer" else "Already up to date")
            } catch (e: Exception) {
                toast(e.message ?: "Sync failed")
            }
            reload++
            refreshing = false
        }
    }

    fun withFile(item: Item, action: (java.io.File) -> Unit) {
        scope.launch {
            download = Transfer("Downloading ${item.name}", 0, item.size, 0, false)
            try {
                val file = Transfers.fetch(context, item) { done, total, speed ->
                    download = Transfer("Downloading ${item.name}", done, total, speed, false)
                }
                action(file)
            } catch (e: Exception) {
                toast(e.message ?: "Download failed")
            }
            download = null
        }
    }

    fun saveToPhone(item: Item) = withFile(item) { file ->
        scope.launch {
            try { toast("Saved to " + Transfers.saveToDownloads(context, file, item.mime)) } catch (e: Exception) { toast(e.message ?: "Could not save") }
        }
    }

    fun open(item: Item, list: List<Item>) {
        if (item.dir) {
            tab = "files"; category = null; query = ""; searching = false; folderId = item.id
            return
        }
        if (item.broken) {
            toast("This file is damaged: some of its data was deleted from Telegram")
            return
        }
        val files = list.filter { !it.dir }
        preview = files to files.indexOfFirst { it.id == item.id }.coerceAtLeast(0)
    }

    fun goBack() {
        when {
            subpage != null -> subpage = null
            searching -> { searching = false; query = "" }
            category != null -> category = null
            tab == "starred" -> tab = "menu"
            tab == "files" && folderId != ROOT -> folderId = page?.path?.dropLast(1)?.lastOrNull()?.id ?: ROOT
            else -> { tab = "files"; folderId = ROOT }
        }
    }

    BackHandler(enabled = subpage != null || searching || category != null || (tab == "files" && folderId != ROOT) || tab != "files") { goBack() }

    val summary = Uploader.summary(tasks)
    val state = HomeState(
        tab = tab,
        title = when {
            category != null -> CATEGORIES.first { it.first == category }.second
            tab == "files" -> page?.path?.lastOrNull()?.name?.takeIf { folderId != ROOT } ?: "My Drive"
            tab == "photos" -> "Photos"
            tab == "recent" -> "Recent"
            tab == "starred" -> "Starred"
            else -> "Menu"
        },
        canGoBack = category != null || tab == "starred" || (tab == "files" && folderId != ROOT),
        atRoot = tab == "files" && folderId == ROOT && category == null,
        items = items,
        path = page?.path.orEmpty(),
        usage = usage,
        category = category,
        searching = searching,
        query = query,
        grid = grid,
        loading = loading,
        refreshing = refreshing,
        loadedOnce = loadedOnce,
        transfer = download ?: summary?.let { s ->
            val left = s.active + s.waiting
            Transfer(if (left > 1) "Uploading $left files" else "Uploading ${s.current?.name.orEmpty()}", s.doneBytes, s.totalBytes, s.speed, true)
        },
        accountName = profile?.optString("name").orEmpty(),
        menu = MenuInfo(
            name = profile?.optString("name").orEmpty(),
            details = listOf(profile?.optString("phone").orEmpty(), profile?.optString("username").orEmpty()).filter { it.isNotBlank() }.joinToString("  ·  "),
            usage = usage,
            backup = backup,
            queue = summary,
            failed = tasks.count { it.state == "failed" },
            fastEncryption = fast,
        ),
    )
    HomeContent(
        state,
        HomeActions(
            onBack = { goBack() },
            onTab = { key ->
                if (tab == key && key == "files") folderId = ROOT
                tab = key; category = null; searching = false; query = ""
            },
            onSearchOpen = { searching = true },
            onQuery = { query = it },
            onSearchClose = { searching = false; query = "" },
            onToggleGrid = { grid = !grid },
            onRefresh = { refresh() },
            onOpen = { open(it, items) },
            onMore = { sheet = it },
            onCategory = { category = it },
            onCrumb = { folderId = it },
            onUpload = { newSheet = true },
            onAvatar = { tab = "menu"; category = null; searching = false },
            onTransfers = { subpage = "transfers" },
            menu = MenuActions(
                onBackup = { subpage = "backup" },
                onGoogle = { subpage = "google" },
                onTransfers = { subpage = "transfers" },
                onStarred = { tab = "starred" },
                onLinks = { showActiveLinks = true },
                onRelay = { subpage = "relay" },
                onSync = { refresh() },
                onBattery = {
                    try {
                        context.startActivity(Intent(android.provider.Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
                    } catch (_: Exception) {
                        toast("Open Settings > Apps > TDrive > Battery and choose Unrestricted")
                    }
                },
                onSignOut = { confirmSignOut = true },
            ),
        ),
    )

    when (subpage) {
        "backup" -> CompositionLocalProvider(LocalAlbumCover provides rememberAlbumCoverLoader()) { BackupScreen(
            status = backup,
            albums = albums,
            hasPermission = remember(permissionTick) { PhoneBackup.hasPermission(context) },
            onBack = { subpage = null },
            onAllow = { mediaPermission.launch(PhoneBackup.permissions()) },
            onEnabled = { on ->
                val chosen = if (on && backup.albums.isEmpty()) albums.filter { a ->
                    a.name.equals("Camera", true) || a.name.contains("DCIM", true) || a.name.contains("Screenshot", true)
                }.map { it.id }.toSet().ifEmpty { albums.take(1).map { it.id }.toSet() } else null
                PhoneBackup.update(context, enabled = on, albums = chosen)
            },
            onAlbum = { id, on -> PhoneBackup.update(context, albums = if (on) backup.albums + id else backup.albums - id) },
            onVideos = { PhoneBackup.update(context, videos = it) },
            onWifi = { PhoneBackup.update(context, wifiOnly = it) },
            onBackUpNow = { PhoneBackup.scan(context); toast("Checking for new photos") },
            onRestore = { PhoneBackup.restore(context) },
        ) }
        "relay" -> RelaySetupScreen(onBack = { subpage = null }, toast = { toast(it) })
        "google" -> GoogleImportScreen(onBack = { subpage = null }, onFinished = { reload++ }, toast = { toast(it) })
        "transfers" -> TransfersScreen(
            tasks = tasks,
            onBack = { subpage = null },
            onRetry = { Uploader.retryFailed(context) },
            onClear = { Uploader.clearFinished() },
        )
    }

    if (newSheet) {
        NewSheet(
            onDismiss = { newSheet = false },
            onFiles = { newSheet = false; picker.launch(arrayOf("*/*")) },
            onFolderUpload = { newSheet = false; treePicker.launch(null) },
            onNewFolder = { newSheet = false; newFolder = true },
            onDriveLink = { newSheet = false; subpage = "google" },
        )
    }

    if (newFolder) {
        NewFolderDialog(onDismiss = { newFolder = false }) { name ->
            newFolder = false
            scope.launch {
                try {
                    Bridge.mkdir(currentFolder(), name)
                    reload++
                    try { Bridge.backup() } catch (_: Exception) { }
                } catch (e: Exception) {
                    toast(e.message ?: "Could not create folder")
                }
            }
        }
    }

    if (confirmSignOut) {
        AlertDialog(
            onDismissRequest = { confirmSignOut = false },
            containerColor = Surface2,
            title = { Text("Sign out of TDrive?") },
            text = { Text("Your files stay safe in your Telegram. You will need your phone number and TDrive password to sign in again.", color = Text2) },
            confirmButton = {
                TextButton(onClick = {
                    confirmSignOut = false
                    scope.launch {
                        Uploader.cancelWaiting()
                        PhoneBackup.update(context, enabled = false)
                        SecretStore.clear(context)
                        try { Bridge.logOut() } catch (_: Exception) { }
                        onSignedOut()
                    }
                }) { Text("Sign out", color = Danger) }
            },
            dismissButton = { TextButton(onClick = { confirmSignOut = false }) { Text("Cancel") } },
        )
    }

    sheet?.let { item ->
        FileSheet(
            item = item,
            onDismiss = { sheet = null },
            onPreview = { sheet = null; open(item, items) },
            onSave = { sheet = null; saveToPhone(item) },
            onOpenWith = { sheet = null; withFile(item) { Transfers.openWith(context, it, item.mime) } },
            onSend = { sheet = null; withFile(item) { Transfers.share(context, it, item.mime) } },
            onLink = { sheet = null; shareTarget = item },
        )
    }

    preview?.let { (list, index) ->
        PreviewScreen(
            items = list,
            start = index,
            onClose = { preview = null },
            onSave = { saveToPhone(it) },
            onOpenWith = { item -> withFile(item) { Transfers.openWith(context, it, item.mime) } },
            onShare = { item -> withFile(item) { Transfers.share(context, it, item.mime) } },
            onLink = { item -> shareTarget = item },
        )
    }

    shareTarget?.let { item -> ShareLinkDialog(item = item, onDismiss = { shareTarget = null }, onToast = { toast(it) }) }
    if (showActiveLinks) ActiveLinksDialog(onDismiss = { showActiveLinks = false }, onToast = { toast(it) })
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun HomeContent(state: HomeState, actions: HomeActions) {
    Scaffold(
        containerColor = Bg,
        topBar = {
            SearchBarRow(
                active = state.searching,
                query = state.query,
                avatarName = state.accountName,
                onActivate = actions.onSearchOpen,
                onQuery = actions.onQuery,
                onClose = actions.onSearchClose,
                onAvatar = actions.onAvatar,
            )
        },
        floatingActionButton = {
            if ((state.tab == "files" || state.tab == "photos") && !state.searching && state.category == null) {
                ExtendedFloatingActionButton(
                    onClick = actions.onUpload,
                    containerColor = AccentContainer,
                    contentColor = OnAccentContainer,
                    shape = RoundedCornerShape(16.dp),
                    expanded = state.transfer == null,
                    icon = { Icon(Icons.Filled.Add, "New") },
                    text = { Text("New", style = MaterialTheme.typography.labelLarge) },
                )
            }
        },
        bottomBar = {
            Column {
                state.transfer?.let { t -> Box(Modifier.clickable(enabled = t.upload, onClick = actions.onTransfers)) { TransferStrip(t) } }
                BottomNav(state.tab, actions.onTab)
            }
        },
    ) { padding ->
        Column(Modifier.padding(padding).fillMaxSize()) {
            if (state.tab == "menu" && !state.searching) {
                MenuContent(state.menu, actions.menu)
                return@Column
            }
            if (!state.searching) {
                TitleRow(
                    title = state.title,
                    canGoBack = state.canGoBack,
                    onBack = actions.onBack,
                    showToggle = state.tab != "photos" && state.category != "photos",
                    grid = state.grid,
                    onToggleGrid = actions.onToggleGrid,
                )
            }
            Box(Modifier.fillMaxWidth().height(2.dp)) {
                if (state.loading && !state.refreshing) {
                    LinearProgressIndicator(color = Accent, trackColor = Color.Transparent, modifier = Modifier.fillMaxSize())
                }
            }
            PullToRefreshBox(isRefreshing = state.refreshing, onRefresh = actions.onRefresh, modifier = Modifier.fillMaxSize()) {
                if (state.tab == "photos" && !state.searching) {
                    GalleryGrid(state.items, state.loadedOnce, actions.onOpen, actions.onMore)
                } else {
                    FileCollection(state, actions)
                }
            }
        }
    }
}

@Composable
private fun Avatar(name: String, size: Int, onClick: (() -> Unit)? = null) {
    val modifier = Modifier.size(size.dp).clip(CircleShape).background(avatarColor(name))
    Box(if (onClick != null) modifier.clickable(onClick = onClick) else modifier, contentAlignment = Alignment.Center) {
        Text(
            initials(name), color = Color(0xFF1F1F1F),
            style = if (size >= 56) MaterialTheme.typography.headlineSmall else MaterialTheme.typography.titleSmall,
        )
    }
}

@Composable
private fun SearchBarRow(
    active: Boolean,
    query: String,
    avatarName: String,
    onActivate: () -> Unit,
    onQuery: (String) -> Unit,
    onClose: () -> Unit,
    onAvatar: () -> Unit,
) {
    Row(
        Modifier.fillMaxWidth().padding(start = 16.dp, end = 16.dp, top = 8.dp, bottom = 4.dp).height(56.dp)
            .clip(RoundedCornerShape(28.dp)).background(Surface2)
            .clickable(enabled = !active, onClick = onActivate)
            .padding(start = 4.dp, end = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (active) {
            IconButton(onClick = onClose) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Close search", tint = Text1) }
            Box(Modifier.weight(1f)) {
                BasicTextField(
                    value = query,
                    onValueChange = onQuery,
                    singleLine = true,
                    textStyle = MaterialTheme.typography.bodyLarge.copy(color = Text1),
                    cursorBrush = SolidColor(Accent),
                    modifier = Modifier.fillMaxWidth(),
                )
                if (query.isEmpty()) Text("Search in Drive", style = MaterialTheme.typography.bodyLarge, color = Text3)
            }
            if (query.isNotEmpty()) {
                IconButton(onClick = { onQuery("") }) { Icon(Icons.Filled.Close, "Clear", tint = Text2) }
            }
        } else {
            Box(Modifier.size(48.dp), contentAlignment = Alignment.Center) { Icon(Icons.Outlined.Search, null, tint = Text2) }
            Text("Search in Drive", style = MaterialTheme.typography.bodyLarge, color = Text2, modifier = Modifier.weight(1f))
            Avatar(avatarName, 32, onAvatar)
        }
    }
}

@Composable
private fun TitleRow(
    title: String,
    canGoBack: Boolean,
    onBack: () -> Unit,
    showToggle: Boolean,
    grid: Boolean,
    onToggleGrid: () -> Unit,
) {
    Row(
        Modifier.fillMaxWidth().height(56.dp).padding(start = if (canGoBack) 4.dp else 16.dp, end = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (canGoBack) IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back", tint = Text1) }
        Text(title, style = MaterialTheme.typography.titleLarge, color = Text1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
        if (showToggle) {
            IconButton(onClick = onToggleGrid) {
                Icon(if (grid) Icons.AutoMirrored.Filled.ViewList else Icons.Filled.GridView, if (grid) "List view" else "Grid view", tint = Text2)
            }
        }
    }
}

@Composable
private fun TypeChips(onCategory: (String) -> Unit) {
    Row(
        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp).padding(bottom = 8.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        CATEGORIES.take(4).forEach { (key, label, _) ->
            Row(
                Modifier.height(32.dp).clip(RoundedCornerShape(8.dp)).border(1.dp, Stroke, RoundedCornerShape(8.dp))
                    .clickable { onCategory(key) }.padding(start = 8.dp, end = 12.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(kindIcon(key), null, tint = Text2, modifier = Modifier.size(18.dp))
                Spacer(Modifier.width(8.dp))
                Text(label, style = MaterialTheme.typography.labelLarge, color = Text2)
            }
        }
    }
}

@Composable
private fun Breadcrumbs(path: List<Crumb>, onClick: (Int) -> Unit) {
    if (path.size <= 2) return
    Row(
        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 12.dp).padding(bottom = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        path.dropLast(1).forEach { crumb ->
            Text(
                crumb.name, style = MaterialTheme.typography.bodyMedium, color = Text2,
                modifier = Modifier.clip(RoundedCornerShape(8.dp)).clickable { onClick(crumb.id) }.padding(horizontal = 4.dp, vertical = 4.dp),
            )
            Icon(Icons.Filled.ChevronRight, null, tint = Text3, modifier = Modifier.size(16.dp))
        }
    }
}

@Composable
private fun SectionLabel(text: String) {
    Text(text, style = MaterialTheme.typography.titleSmall, color = Text2, modifier = Modifier.padding(top = 8.dp, bottom = 4.dp))
}

@Composable
private fun TransferStrip(t: Transfer) {
    Column(Modifier.fillMaxWidth().background(Surface1)) {
        LinearProgressIndicator(progress = { t.fraction }, color = Accent, trackColor = Surface3, modifier = Modifier.fillMaxWidth().height(3.dp))
        Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 10.dp), verticalAlignment = Alignment.CenterVertically) {
            Icon(if (t.upload) Icons.Filled.Upload else Icons.Filled.Download, null, tint = Accent, modifier = Modifier.size(20.dp))
            Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f)) {
                Text(t.label, style = MaterialTheme.typography.bodyMedium, color = Text1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(progressLine(t.done, t.total, t.speed), style = MaterialTheme.typography.labelMedium, color = Text2, maxLines = 1)
            }
            Spacer(Modifier.width(12.dp))
            Text("${(t.fraction * 100).toInt()}%", style = MaterialTheme.typography.titleSmall, color = Accent)
        }
    }
}

private data class NavEntry(val key: String, val label: String, val selected: ImageVector, val unselected: ImageVector)

@Composable
private fun BottomNav(tab: String, onTab: (String) -> Unit) {
    NavigationBar(containerColor = Surface1, tonalElevation = 0.dp) {
        listOf(
            NavEntry("files", "Files", Icons.Filled.Folder, Icons.Outlined.Folder),
            NavEntry("photos", "Photos", Icons.Filled.Photo, Icons.Outlined.Photo),
            NavEntry("recent", "Recent", Icons.Filled.Schedule, Icons.Outlined.Schedule),
            NavEntry("menu", "Menu", Icons.Filled.Menu, Icons.Outlined.Menu),
        ).forEach { e ->
            NavigationBarItem(
                selected = tab == e.key || (e.key == "menu" && tab == "starred"),
                onClick = { onTab(e.key) },
                icon = { Icon(if (tab == e.key) e.selected else e.unselected, e.label) },
                label = { Text(e.label, style = MaterialTheme.typography.labelMedium) },
                colors = NavigationBarItemDefaults.colors(
                    selectedIconColor = OnAccentContainer, selectedTextColor = Text1,
                    unselectedIconColor = Text2, unselectedTextColor = Text2,
                    indicatorColor = AccentContainer,
                ),
            )
        }
    }
}

private data class EmptyInfo(val icon: ImageVector, val title: String, val text: String)

private fun emptyFor(state: HomeState): EmptyInfo? = when {
    !state.loadedOnce -> null
    state.searching && state.query.isBlank() -> EmptyInfo(Icons.Outlined.Search, "Search your drive", "Find files and folders by name")
    state.searching -> EmptyInfo(Icons.Outlined.Search, "No results", "Try a different name")
    state.tab == "starred" -> EmptyInfo(Icons.Outlined.StarBorder, "No starred files", "Files you star on your computer appear here")
    state.tab == "recent" -> EmptyInfo(Icons.Outlined.Schedule, "No recent files", "Files you open or upload appear here")
    state.category != null -> EmptyInfo(kindIcon(state.category), "Nothing here yet", "Files of this type from every folder appear here")
    else -> EmptyInfo(Icons.Outlined.FolderOpen, "This folder is empty", "Tap New to upload files from your phone")
}

@Composable
private fun FileCollection(state: HomeState, actions: HomeActions) {
    val photos = state.category == "photos" && !state.searching
    val grid = state.grid || photos
    val showLocation = state.tab != "files" || state.searching
    val folders = state.items.filter { it.dir }
    val files = state.items.filter { !it.dir }
    val full: LazyGridItemSpanScope.() -> GridItemSpan = { GridItemSpan(maxLineSpan) }
    LazyVerticalGrid(
        columns = when {
            photos -> GridCells.Adaptive(104.dp)
            grid -> GridCells.Adaptive(156.dp)
            else -> GridCells.Fixed(1)
        },
        contentPadding = PaddingValues(start = if (grid && !photos) 16.dp else 0.dp, end = if (grid && !photos) 16.dp else 0.dp, bottom = 96.dp),
        horizontalArrangement = Arrangement.spacedBy(if (photos) 2.dp else 12.dp),
        verticalArrangement = Arrangement.spacedBy(if (photos) 2.dp else if (grid) 12.dp else 0.dp),
        modifier = Modifier.fillMaxSize(),
    ) {
        val bleed = if (grid && !photos) Modifier.bleed(16.dp) else Modifier
        if (state.atRoot && !state.searching) item(span = full) { Box(bleed) { TypeChips(actions.onCategory) } }
        if (state.tab == "files" && !state.searching) item(span = full) { Box(bleed) { Breadcrumbs(state.path, actions.onCrumb) } }
        if (state.items.isEmpty()) {
            emptyFor(state)?.let { info -> item(span = full) { EmptyState(info) } }
        }
        if (grid && !photos) {
            if (folders.isNotEmpty()) item(span = full) { SectionLabel("Folders") }
            items(folders, key = { it.id }) { FolderTile(it, actions) }
            if (files.isNotEmpty()) item(span = full) { SectionLabel("Files") }
            items(files, key = { it.id }) { GridCard(it, actions) }
        } else {
            items(state.items, key = { it.id }) { item ->
                if (photos) PhotoCell(item, actions) else FileRow(item, showLocation, actions)
            }
        }
    }
}

private fun Modifier.bleed(edge: Dp): Modifier = layout { measurable, constraints ->
    val extra = (edge * 2).roundToPx()
    val placeable = measurable.measure(constraints.copy(minWidth = constraints.minWidth + extra, maxWidth = constraints.maxWidth + extra))
    layout(constraints.maxWidth, placeable.height) { placeable.place(-extra / 2, 0) }
}

@Composable
private fun EmptyState(info: EmptyInfo) {
    Column(Modifier.fillMaxWidth().padding(top = 96.dp, start = 48.dp, end = 48.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        Icon(info.icon, null, tint = Text3, modifier = Modifier.size(56.dp))
        Spacer(Modifier.height(16.dp))
        Text(info.title, style = MaterialTheme.typography.titleMedium, color = Text1)
        Spacer(Modifier.height(4.dp))
        Text(info.text, style = MaterialTheme.typography.bodyMedium, color = Text2, textAlign = TextAlign.Center)
    }
}

private fun supporting(item: Item, showLocation: Boolean): String = when {
    item.broken -> "Damaged: data deleted from Telegram"
    item.dir -> if (showLocation) item.location ?: "Folder" else "Folder"
    showLocation && item.location != null -> item.location
    else -> "${friendlyDate(item.modified)}  ·  ${humanSize(item.size)}"
}

@Composable
private fun FileIcon(item: Item, size: Int) {
    if (isImage(item)) {
        Box(Modifier.size(size.dp).clip(RoundedCornerShape(8.dp)).background(Surface2), contentAlignment = Alignment.Center) {
            Thumb(item, (size * 0.55).toInt())
        }
    } else {
        Box(Modifier.size(size.dp), contentAlignment = Alignment.Center) {
            Icon(kindIcon(item.kind), null, tint = kindColor(item.kind), modifier = Modifier.size((size * 0.6).dp))
        }
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun FileRow(item: Item, showLocation: Boolean, actions: HomeActions) {
    Row(
        Modifier.fillMaxWidth().height(64.dp)
            .combinedClickable(onClick = { actions.onOpen(item) }, onLongClick = { actions.onMore(item) })
            .padding(start = 16.dp, end = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        FileIcon(item, 40)
        Spacer(Modifier.width(16.dp))
        Column(Modifier.weight(1f)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(item.name, style = MaterialTheme.typography.bodyLarge, color = if (item.broken) Danger else Text1,
                    maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false))
                if (item.starred) {
                    Spacer(Modifier.width(6.dp))
                    Icon(Icons.Filled.Star, "Starred", tint = Text2, modifier = Modifier.size(14.dp))
                }
            }
            Text(supporting(item, showLocation), style = MaterialTheme.typography.bodySmall, color = if (item.broken) Danger else Text2,
                maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        IconButton(onClick = { actions.onMore(item) }) { Icon(Icons.Filled.MoreVert, "More options", tint = Text2) }
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun FolderTile(item: Item, actions: HomeActions) {
    Row(
        Modifier.height(48.dp).clip(RoundedCornerShape(12.dp)).background(Surface1)
            .combinedClickable(onClick = { actions.onOpen(item) }, onLongClick = { actions.onMore(item) })
            .padding(start = 12.dp, end = 0.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(Icons.Filled.Folder, null, tint = Text2, modifier = Modifier.size(22.dp))
        Spacer(Modifier.width(12.dp))
        Text(item.name, style = MaterialTheme.typography.titleSmall, color = Text1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
        IconButton(onClick = { actions.onMore(item) }) { Icon(Icons.Filled.MoreVert, "More options", tint = Text2, modifier = Modifier.size(20.dp)) }
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun GridCard(item: Item, actions: HomeActions) {
    Column(
        Modifier.clip(RoundedCornerShape(12.dp)).background(Surface1)
            .combinedClickable(onClick = { actions.onOpen(item) }, onLongClick = { actions.onMore(item) }),
    ) {
        Row(Modifier.fillMaxWidth().height(48.dp).padding(start = 12.dp), verticalAlignment = Alignment.CenterVertically) {
            Icon(kindIcon(item.kind), null, tint = kindColor(item.kind), modifier = Modifier.size(20.dp))
            Spacer(Modifier.width(10.dp))
            Text(item.name, style = MaterialTheme.typography.titleSmall, color = if (item.broken) Danger else Text1,
                maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            IconButton(onClick = { actions.onMore(item) }) { Icon(Icons.Filled.MoreVert, "More options", tint = Text2, modifier = Modifier.size(20.dp)) }
        }
        Box(
            Modifier.fillMaxWidth().aspectRatio(1.15f).padding(start = 8.dp, end = 8.dp, bottom = 8.dp)
                .clip(RoundedCornerShape(8.dp)).background(Surface2),
            contentAlignment = Alignment.Center,
        ) {
            if (isImage(item)) Thumb(item, 48)
            else Icon(kindIcon(item.kind), null, tint = kindColor(item.kind), modifier = Modifier.size(48.dp))
        }
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun PhotoCell(item: Item, actions: HomeActions) {
    Box(
        Modifier.aspectRatio(1f).background(Surface1)
            .combinedClickable(onClick = { actions.onOpen(item) }, onLongClick = { actions.onMore(item) }),
        contentAlignment = Alignment.Center,
    ) {
        Thumb(item, 32)
        if (item.starred) Icon(Icons.Filled.Star, "Starred", tint = Color.White, modifier = Modifier.align(Alignment.TopEnd).padding(6.dp).size(14.dp))
    }
}

@Composable
fun Thumb(item: Item, iconSize: Int = 36) {
    val loader = LocalThumbLoader.current
    var bitmap by remember(item.id) { mutableStateOf<ImageBitmap?>(null) }
    LaunchedEffect(item.id) {
        bitmap = try {
            loader(item.id)?.let { bytes -> withContext(Dispatchers.Default) { BitmapFactory.decodeByteArray(bytes, 0, bytes.size)?.asImageBitmap() } }
        } catch (e: Exception) {
            null
        }
    }
    val bmp = bitmap
    if (bmp != null) Image(bmp, contentDescription = item.name, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
    else Icon(kindIcon(item.kind), null, tint = kindColor(item.kind), modifier = Modifier.size(iconSize.dp))
}

@Composable
fun KindBadge(kind: String, size: Int) {
    Box(Modifier.size(size.dp).clip(CircleShape).background(Surface2), contentAlignment = Alignment.Center) {
        Icon(kindIcon(kind), null, tint = kindColor(kind), modifier = Modifier.size((size * 0.5).dp))
    }
}

@Composable
private fun BrowseList(usage: Usage?, onCategory: (String) -> Unit) {
    Column(Modifier.fillMaxSize()) {
        Row(
            Modifier.padding(horizontal = 16.dp, vertical = 8.dp).fillMaxWidth().clip(RoundedCornerShape(16.dp)).background(Surface1).padding(16.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(Icons.Outlined.Cloud, null, tint = Accent)
            Spacer(Modifier.width(16.dp))
            Column(Modifier.weight(1f)) {
                Text(usage?.let { "${humanSize(it.used)} used" } ?: "Storage", style = MaterialTheme.typography.titleMedium, color = Text1)
                Text(usage?.let { "${it.files} files in your Telegram  ·  no storage limit" } ?: "Loading", style = MaterialTheme.typography.bodySmall, color = Text2)
            }
        }
        Spacer(Modifier.height(8.dp))
        CATEGORIES.forEach { (key, label, _) ->
            val stat = usage?.categories?.get(key)
            Row(Modifier.fillMaxWidth().height(72.dp).clickable { onCategory(key) }.padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                KindBadge(key, 40)
                Spacer(Modifier.width(16.dp))
                Column(Modifier.weight(1f)) {
                    Text(label, style = MaterialTheme.typography.bodyLarge, color = Text1)
                    Text(if (stat != null) "${stat.first} files  ·  ${humanSize(stat.second)}" else "No files", style = MaterialTheme.typography.bodySmall, color = Text2)
                }
                Icon(Icons.Filled.ChevronRight, null, tint = Text3)
            }
        }
    }
}

@Composable
private fun SheetRow(icon: ImageVector, label: String, tint: Color = Text1, onClick: () -> Unit) {
    Row(Modifier.fillMaxWidth().height(56.dp).clickable(onClick = onClick).padding(horizontal = 24.dp), verticalAlignment = Alignment.CenterVertically) {
        Icon(icon, null, tint = if (tint == Text1) Text2 else tint)
        Spacer(Modifier.width(24.dp))
        Text(label, style = MaterialTheme.typography.bodyLarge, color = tint)
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun FileSheet(
    item: Item,
    onDismiss: () -> Unit,
    onPreview: () -> Unit,
    onSave: () -> Unit,
    onOpenWith: () -> Unit,
    onSend: () -> Unit,
    onLink: () -> Unit,
) {
    ModalBottomSheet(onDismissRequest = onDismiss, containerColor = Surface1) {
        Column(Modifier.padding(bottom = 24.dp)) {
            Row(Modifier.padding(horizontal = 24.dp).padding(bottom = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                Icon(kindIcon(item.kind), null, tint = kindColor(item.kind), modifier = Modifier.size(24.dp))
                Spacer(Modifier.width(16.dp))
                Column(Modifier.weight(1f)) {
                    Text(item.name, style = MaterialTheme.typography.titleMedium, color = Text1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Text(if (item.dir) "Folder" else "${humanSize(item.size)}  ·  ${friendlyDate(item.modified)}", style = MaterialTheme.typography.bodySmall, color = Text2)
                }
            }
            HorizontalDivider(color = Stroke)
            Spacer(Modifier.height(8.dp))
            if (item.dir) {
                SheetRow(Icons.Outlined.FolderOpen, "Open", onClick = onPreview)
                SheetRow(Icons.Filled.Link, "Share link (choose how long)", onClick = onLink)
            } else {
                SheetRow(Icons.Outlined.Visibility, "Preview", onClick = onPreview)
                SheetRow(Icons.Filled.Download, "Download", onClick = onSave)
                SheetRow(Icons.Filled.OpenInNew, "Open with", onClick = onOpenWith)
                SheetRow(Icons.Filled.Share, "Send a copy", onClick = onSend)
                SheetRow(Icons.Filled.Link, "Share link (choose how long)", onClick = onLink)
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun AccountSheet(
    profile: JSONObject?,
    usage: Usage?,
    fastEncryption: Boolean?,
    onDismiss: () -> Unit,
    onRefresh: () -> Unit,
    onSignOut: () -> Unit,
) {
    val name = profile?.optString("name").orEmpty()
    val details = listOf(profile?.optString("phone").orEmpty(), profile?.optString("username").orEmpty()).filter { it.isNotBlank() }
    ModalBottomSheet(onDismissRequest = onDismiss, containerColor = Surface1) {
        Column(Modifier.fillMaxWidth().padding(bottom = 24.dp)) {
            Row(Modifier.padding(horizontal = 24.dp).padding(bottom = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                Avatar(name, 48)
                Spacer(Modifier.width(16.dp))
                Column {
                    Text(name.ifBlank { "Your account" }, style = MaterialTheme.typography.titleMedium, color = Text1)
                    if (details.isNotEmpty()) Text(details.joinToString("  ·  "), style = MaterialTheme.typography.bodyMedium, color = Text2)
                }
            }
            Column(Modifier.padding(horizontal = 16.dp).fillMaxWidth().clip(RoundedCornerShape(16.dp)).background(Surface2).padding(16.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Outlined.Cloud, null, tint = Accent, modifier = Modifier.size(20.dp))
                    Spacer(Modifier.width(12.dp))
                    Text(usage?.let { "${humanSize(it.used)} used  ·  ${it.files} files" } ?: "Loading", style = MaterialTheme.typography.bodyLarge, color = Text1)
                }
                Spacer(Modifier.height(10.dp))
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Outlined.Lock, null, tint = Text2, modifier = Modifier.size(20.dp))
                    Spacer(Modifier.width(12.dp))
                    Text("Encrypted on your devices before upload", style = MaterialTheme.typography.bodyMedium, color = Text2)
                }
                fastEncryption?.let { on ->
                    Spacer(Modifier.height(10.dp))
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Box(Modifier.size(20.dp), contentAlignment = Alignment.Center) {
                            Box(Modifier.size(8.dp).clip(CircleShape).background(if (on) Success else Danger))
                        }
                        Spacer(Modifier.width(12.dp))
                        Text(if (on) "Fast encryption is on" else "Fast encryption is off, transfers will be slow",
                            style = MaterialTheme.typography.bodyMedium, color = if (on) Text2 else Danger)
                    }
                }
            }
            Spacer(Modifier.height(8.dp))
            SheetRow(Icons.Filled.Sync, "Sync with my computer", onClick = onRefresh)
            SheetRow(Icons.AutoMirrored.Filled.Logout, "Sign out", tint = Danger, onClick = onSignOut)
        }
    }
}

@Composable
private fun ShareLinkDialog(item: Item, onDismiss: () -> Unit, onToast: (String) -> Unit) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var info by remember { mutableStateOf<ShareInfo?>(null) }
    var err by remember { mutableStateOf<String?>(null) }
    var expiresAt by remember { mutableStateOf(0.0) }
    var remaining by remember { mutableStateOf(0L) }
    var selectedMinutes by remember { mutableStateOf(5.0) }
    var showCustom by remember { mutableStateOf(false) }
    var customVal by remember { mutableStateOf("2") }
    var customUnit by remember { mutableStateOf(525600.0) } // years by default
    val presets = listOf(
        "5m" to 5.0, "1h" to 60.0, "24h" to 1440.0, "7d" to 10080.0,
        "30d" to 43200.0, "1y" to 525600.0, "10y" to 5256000.0,
    )
    val units = listOf("min" to 1.0, "hrs" to 60.0, "days" to 1440.0, "yrs" to 525600.0)

    fun copyUrl(url: String) {
        val cm = context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
        cm.setPrimaryClip(ClipData.newPlainText("TDrive link", url))
        onToast("Link copied")
    }

    var started by remember { mutableStateOf(false) }
    var progDone by remember { mutableStateOf(0L) }
    var progTotal by remember { mutableStateOf(0L) }
    var progLabel by remember { mutableStateOf("Connecting to cloud relay...") }

    LaunchedEffect(started) {
        if (!started) return@LaunchedEffect
        val poller = launch {
            while (info == null && err == null) {
                try {
                    val (d, t, l) = Bridge.shareProgress()
                    progDone = d; progTotal = t
                    if (l.isNotEmpty()) progLabel = l
                } catch (_: Exception) { }
                delay(250)
            }
        }
        try {
            ShareKeepAliveService.start(context)
            val res = Bridge.shareLink(item.id, selectedMinutes)
            info = res
            expiresAt = Bridge.setShareDuration(res.token, selectedMinutes)
            copyUrl(res.url)
        } catch (e: Exception) {
            ShareKeepAliveService.stop(context)
            err = e.message ?: "Could not create a link"
        } finally {
            poller.cancel()
        }
    }

    LaunchedEffect(expiresAt) {
        while (expiresAt > 0) {
            val left = (expiresAt - System.currentTimeMillis() / 1000.0).toLong()
            remaining = left.coerceAtLeast(0L)
            if (left <= 0L) break
            delay(1000)
        }
    }

    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = Surface2,
        title = { Text("Link to \"${item.name}\"", style = MaterialTheme.typography.titleLarge, maxLines = 2, overflow = TextOverflow.Ellipsis) },
        text = {
            Column {
                Text(
                    if (item.dir) "Anyone with this link can browse and download files in this folder while TDrive is open."
                    else "Anyone with this link can download this file while TDrive is open.",
                    style = MaterialTheme.typography.bodyMedium, color = Text2,
                )
                Spacer(Modifier.height(10.dp))
                Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    presets.forEach { (label, mins) ->
                        val active = !showCustom && selectedMinutes == mins
                        FilterChip(
                            selected = active,
                            onClick = {
                                showCustom = false
                                selectedMinutes = mins
                                info?.let { s ->
                                    scope.launch {
                                        try { expiresAt = Bridge.setShareDuration(s.token, mins) } catch (_: Exception) { }
                                    }
                                }
                            },
                            label = { Text(label) },
                        )
                    }
                    FilterChip(
                        selected = showCustom,
                        onClick = { showCustom = !showCustom },
                        label = { Text("Custom") },
                    )
                }
                if (showCustom) {
                    Spacer(Modifier.height(8.dp))
                    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        OutlinedTextField(
                            value = customVal,
                            onValueChange = { v: String -> customVal = v.filter { c -> c.isDigit() }.take(3) },
                            singleLine = true,
                            modifier = Modifier.width(72.dp),
                        )
                        units.forEach { (ulabel, umult) ->
                            FilterChip(
                                selected = customUnit == umult,
                                onClick = { customUnit = umult },
                                label = { Text(ulabel) },
                            )
                        }
                    }
                    TextButton(onClick = {
                        val n = customVal.toDoubleOrNull()?.coerceAtLeast(1.0) ?: 1.0
                        val mins = n * customUnit
                        selectedMinutes = mins
                        info?.let { s ->
                            scope.launch {
                                try { expiresAt = Bridge.setShareDuration(s.token, mins) } catch (_: Exception) { }
                            }
                        }
                    }) { Text("Apply duration") }
                }
                Spacer(Modifier.height(12.dp))
                when {
                    err != null -> Text(err!!, style = MaterialTheme.typography.bodyMedium, color = Danger)
                    !started -> Text(
                        "Choose how long this link should stay active, then tap Create link.",
                        style = MaterialTheme.typography.bodySmall, color = Text2,
                    )
                    info == null -> Column(Modifier.fillMaxWidth()) {
                        val pct = if (progTotal > 0L) ((progDone * 100L) / progTotal).toInt().coerceIn(0, 100) else -1
                        Text(
                            if (pct >= 0) "$progLabel ($pct%)" else progLabel,
                            style = MaterialTheme.typography.bodySmall, color = Text1,
                        )
                        Spacer(Modifier.height(8.dp))
                        if (progTotal > 0L) {
                            LinearProgressIndicator(
                                progress = { (progDone.toFloat() / progTotal.toFloat()).coerceIn(0f, 1f) },
                                modifier = Modifier.fillMaxWidth().height(6.dp).clip(RoundedCornerShape(3.dp)),
                                color = Accent, trackColor = Surface3,
                            )
                        } else {
                            LinearProgressIndicator(
                                modifier = Modifier.fillMaxWidth().height(6.dp).clip(RoundedCornerShape(3.dp)),
                                color = Accent, trackColor = Surface3,
                            )
                        }
                    }
                    else -> {
                        Text(
                            info!!.url, style = MaterialTheme.typography.bodyMedium, color = Accent, maxLines = 2, overflow = TextOverflow.Ellipsis,
                            modifier = Modifier.fillMaxWidth().clip(RoundedCornerShape(8.dp)).background(Surface3).clickable { copyUrl(info!!.url) }.padding(12.dp),
                        )
                        Spacer(Modifier.height(8.dp))
                        val expText = when {
                            remaining <= 0L -> "Link expired"
                            remaining >= 31536000L -> "Expires in %dy %dd".format(remaining / 31536000L, (remaining % 31536000L) / 86400L)
                            remaining >= 86400L -> "Expires in %dd %dh".format(remaining / 86400L, (remaining % 86400L) / 3600L)
                            remaining >= 3600L -> "Expires in %dh %dm".format(remaining / 3600L, (remaining % 3600L) / 60L)
                            else -> "Expires in %d:%02d".format(remaining / 60L, remaining % 60L)
                        }
                        Text(expText, style = MaterialTheme.typography.bodySmall, color = Text2)
                    }
                }
            }
        },
        confirmButton = {
            if (!started) {
                TextButton(
                    onClick = { err = null; started = true },
                ) { Text("Create link", color = Accent) }
            } else {
                info?.let { s ->
                    TextButton(onClick = {
                        val send = Intent(Intent.ACTION_SEND).apply { type = "text/plain"; putExtra(Intent.EXTRA_TEXT, s.url) }
                        context.startActivity(Intent.createChooser(send, "Share link").addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                    }) { Text("Send") }
                } ?: TextButton(onClick = onDismiss) { Text("Close") }
            }
        },
        dismissButton = {
            if (!started) {
                TextButton(onClick = onDismiss) { Text("Cancel") }
            } else {
                info?.let { s ->
                Row {
                    TextButton(onClick = { scope.launch { try { expiresAt = Bridge.extendShare(s.token) } catch (_: Exception) { } } }) { Text("+5 min") }
                    TextButton(onClick = {
                        scope.launch {
                            try { Bridge.revokeShare(s.token) } catch (_: Exception) { }
                            ShareKeepAliveService.stop(context)
                            info = null
                            started = false
                            expiresAt = 0.0
                            onToast("Link turned off")
                        }
                    }) { Text("Turn off", color = Danger) }
                }
            }
            }
        },
    )
}

@Composable
private fun ActiveLinksDialog(onDismiss: () -> Unit, onToast: (String) -> Unit) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var links by remember { mutableStateOf<List<ShareInfo>>(emptyList()) }
    var loading by remember { mutableStateOf(true) }

    fun reload() {
        scope.launch {
            links = try { Bridge.activeShares() } catch (_: Exception) { emptyList() }
            loading = false
            if (links.isEmpty()) ShareKeepAliveService.stop(context)
        }
    }

    LaunchedEffect(Unit) { reload() }

    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = Surface2,
        title = { Text("Active shared links", style = MaterialTheme.typography.titleLarge) },
        text = {
            when {
                loading -> Row(verticalAlignment = Alignment.CenterVertically) {
                    CircularProgressIndicator(Modifier.size(18.dp), color = Accent, strokeWidth = 2.dp)
                    Spacer(Modifier.width(12.dp))
                    Text("Loading...", color = Text2)
                }
                links.isEmpty() -> Text("No active shared links.", color = Text2)
                else -> Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    links.forEach { s ->
                        val left = ((s.expiresAt - System.currentTimeMillis() / 1000.0).toLong()).coerceAtLeast(0L)
                        val exp = when {
                            left >= 31536000L -> "${left / 31536000L}y ${(left % 31536000L) / 86400L}d"
                            left >= 86400L -> "${left / 86400L}d ${(left % 86400L) / 3600L}h"
                            left >= 3600L -> "${left / 3600L}h ${(left % 3600L) / 60L}m"
                            else -> "${left / 60L}:%02d".format(left % 60L)
                        }
                        Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp)).background(Surface3).padding(10.dp), verticalAlignment = Alignment.CenterVertically) {
                            Column(Modifier.weight(1f)) {
                                Text((if (s.dir) "📁 " else "") + s.name, color = Text1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                if (s.url.isNotBlank()) {
                                    Text(s.url, style = MaterialTheme.typography.bodySmall, color = Accent, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                }
                                Text("Expires in $exp", style = MaterialTheme.typography.bodySmall, color = Text2)
                            }
                            if (s.url.isNotBlank()) {
                                TextButton(onClick = {
                                    val cm = context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
                                    cm.setPrimaryClip(ClipData.newPlainText("TDrive link", s.url))
                                    onToast("Link copied")
                                }) { Text("Copy") }
                            }
                            TextButton(onClick = {
                                scope.launch {
                                    try { Bridge.revokeShare(s.token) } catch (_: Exception) { }
                                    reload()
                                }
                            }) { Text("Stop", color = Danger) }
                        }
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = onDismiss) { Text("Done") } },
        dismissButton = {
            if (links.isNotEmpty()) {
                TextButton(onClick = {
                    scope.launch {
                        links.forEach { try { Bridge.revokeShare(it.token) } catch (_: Exception) { } }
                        ShareKeepAliveService.stop(context)
                        onToast("All links turned off")
                        onDismiss()
                    }
                }) { Text("Turn off all", color = Danger) }
            }
        },
    )
}

@Composable
fun ProvideFakeThumbs(content: @Composable () -> Unit) {
    CompositionLocalProvider(LocalThumbLoader provides { _ -> null }, content = content)
}
