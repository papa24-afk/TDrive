package app.tdrive

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.pdf.PdfRenderer
import android.net.Uri
import android.os.ParcelFileDescriptor
import androidx.compose.runtime.DisposableEffect
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.exoplayer.DefaultLoadControl
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.ui.PlayerView
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.Image
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.filled.Share
import androidx.compose.material.icons.filled.Link
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.detectTransformGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.ChevronLeft
import androidx.compose.material.icons.filled.ChevronRight
import androidx.compose.material.icons.filled.Download
import androidx.compose.material.icons.filled.OpenInNew
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.net.HttpURLConnection
import java.net.URL

private const val IMAGE_LIMIT = 60L * 1024 * 1024
private const val PDF_LIMIT = 60L * 1024 * 1024
private const val TEXT_LIMIT = 512L * 1024
private val TEXT_EXTS = setOf(
    "txt", "md", "markdown", "json", "csv", "tsv", "log", "xml", "yaml", "yml",
    "ini", "cfg", "conf", "toml", "py", "kt", "java", "js", "ts", "html", "css",
    "sh", "bat", "ps1", "sql", "c", "cpp", "h", "rs", "go",
)

private fun extOf(name: String): String = name.substringAfterLast('.', "").lowercase()
private fun isPdf(item: Item): Boolean = extOf(item.name) == "pdf" || item.mime == "application/pdf"
private fun isText(item: Item): Boolean = extOf(item.name) in TEXT_EXTS || item.mime.startsWith("text/")
private const val OFFICE_LIMIT = 60L * 1024 * 1024
private val OFFICE_EXTS = setOf("docx", "docm", "xlsx", "xlsm", "pptx", "pptm")
private fun isOffice(item: Item): Boolean = extOf(item.name) in OFFICE_EXTS

@Composable
fun OfficeViewer(item: Item) {
    var html by remember(item.id) { mutableStateOf<String?>(null) }
    var failed by remember(item.id) { mutableStateOf<String?>(null) }

    LaunchedEffect(item.id) {
        try {
            html = Bridge.officePreview(item.id)
        } catch (e: Exception) {
            failed = e.message ?: "Could not open this document"
        }
    }

    Box(Modifier.fillMaxSize().padding(top = 80.dp, bottom = 84.dp), contentAlignment = Alignment.Center) {
        val page = html
        when {
            page != null -> AndroidView(
                factory = { ctx ->
                    android.webkit.WebView(ctx).apply {
                        settings.javaScriptEnabled = false
                        settings.allowFileAccess = false
                        settings.allowContentAccess = false
                        settings.builtInZoomControls = true
                        settings.displayZoomControls = false
                        settings.loadWithOverviewMode = true
                        settings.useWideViewPort = true
                        setBackgroundColor(android.graphics.Color.WHITE)
                        webViewClient = object : android.webkit.WebViewClient() {
                            override fun shouldOverrideUrlLoading(view: android.webkit.WebView, request: android.webkit.WebResourceRequest) = true
                        }
                        loadDataWithBaseURL(null, page, "text/html", "utf-8", null)
                    }
                },
                modifier = Modifier.fillMaxSize(),
            )
            failed != null -> Text(failed!!, color = Text2, modifier = Modifier.padding(32.dp), textAlign = TextAlign.Center)
            else -> Column(horizontalAlignment = Alignment.CenterHorizontally) {
                CircularProgressIndicator(color = Accent)
                Spacer(Modifier.height(12.dp))
                Text("Opening document...", color = Text2)
            }
        }
    }
}

@Composable
fun PreviewScreen(
    items: List<Item>,
    start: Int,
    onClose: () -> Unit,
    onSave: (Item) -> Unit,
    onOpenWith: (Item) -> Unit,
    onShare: ((Item) -> Unit)? = null,
    onLink: ((Item) -> Unit)? = null,
) {
    var index by remember { mutableIntStateOf(start.coerceIn(0, (items.size - 1).coerceAtLeast(0))) }
    var chrome by remember { mutableStateOf(true) }
    val item = items.getOrNull(index) ?: run { onClose(); return }
    BackHandler { onClose() }
    val media = isMedia(item)

    Box(Modifier.fillMaxSize().background(Color.Black)) {
        when {
            isImage(item) && item.size <= IMAGE_LIMIT -> ZoomableImage(item, onTap = { chrome = !chrome })
            media -> MediaPlayerView(item)
            isPdf(item) && item.size <= PDF_LIMIT -> PdfViewer(item, onTap = { chrome = !chrome })
            isText(item) -> TextViewer(item)
            isOffice(item) && item.size <= OFFICE_LIMIT -> OfficeViewer(item)
            else -> Column(
                Modifier.fillMaxSize().padding(32.dp),
                verticalArrangement = Arrangement.Center,
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                KindBadge(item.kind, 104)
                Spacer(Modifier.height(22.dp))
                Text(item.name, color = Text1, fontSize = 19.sp, fontWeight = FontWeight.SemiBold, textAlign = TextAlign.Center)
                Spacer(Modifier.height(4.dp))
                Text("${humanSize(item.size)}  ·  ${friendlyDate(item.modified)}", color = Text2)
                Spacer(Modifier.height(10.dp))
                Text("There's no preview for this type of file.", color = Text3, fontSize = 13.sp)
                Spacer(Modifier.height(24.dp))
                Button(
                    onClick = { onOpenWith(item) },
                    colors = ButtonDefaults.buttonColors(containerColor = Accent),
                    shape = RoundedCornerShape(16.dp),
                    modifier = Modifier.height(50.dp),
                ) {
                    Icon(Icons.Filled.OpenInNew, null, modifier = Modifier.size(18.dp))
                    Spacer(Modifier.width(8.dp))
                    Text("Open with another app", fontWeight = FontWeight.SemiBold)
                }
            }
        }

        AnimatedVisibility(visible = chrome || media, enter = fadeIn(), exit = fadeOut(), modifier = Modifier.align(Alignment.TopCenter)) {
            Row(
                Modifier.fillMaxWidth()
                    .background(Brush.verticalGradient(listOf(Color(0xE6000000), Color(0x00000000))))
                    .statusBarsPadding().padding(start = 4.dp, end = 8.dp, top = 4.dp, bottom = 18.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                IconButton(onClick = onClose) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Close", tint = Text1) }
                Column(Modifier.weight(1f)) {
                    Text(item.name, color = Text1, fontWeight = FontWeight.SemiBold, fontSize = 16.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Text("${humanSize(item.size)}  ·  ${index + 1} of ${items.size}", color = Text2, fontSize = 12.5.sp)
                }
                if (media) {
                    IconButton(onClick = { if (index > 0) index-- }, enabled = index > 0) {
                        Icon(Icons.Filled.ChevronLeft, "Previous", tint = if (index > 0) Text1 else Text3)
                    }
                    IconButton(onClick = { if (index < items.size - 1) index++ }, enabled = index < items.size - 1) {
                        Icon(Icons.Filled.ChevronRight, "Next", tint = if (index < items.size - 1) Text1 else Text3)
                    }
                    IconButton(onClick = { onSave(item) }) { Icon(Icons.Filled.Download, "Save to phone", tint = Text1) }
                }
            }
        }

        AnimatedVisibility(visible = chrome && !media, enter = fadeIn(), exit = fadeOut(), modifier = Modifier.align(Alignment.BottomCenter)) {
            Row(
                Modifier.fillMaxWidth()
                    .background(Brush.verticalGradient(listOf(Color(0x00000000), Color(0xE6000000))))
                    .navigationBarsPadding().padding(top = 24.dp, bottom = 8.dp),
                horizontalArrangement = Arrangement.SpaceEvenly,
            ) {
                PreviewAction(Icons.Filled.ChevronLeft, "Previous", enabled = index > 0) { index-- }
                if (onShare != null) PreviewAction(Icons.Filled.Share, "Send") { onShare(item) }
                if (onLink != null) PreviewAction(Icons.Filled.Link, "Link") { onLink(item) }
                PreviewAction(Icons.Filled.Download, "Save") { onSave(item) }
                PreviewAction(Icons.Filled.OpenInNew, "Open with") { onOpenWith(item) }
                PreviewAction(Icons.Filled.ChevronRight, "Next", enabled = index < items.size - 1) { index++ }
            }
        }
    }
}

@Composable
private fun PreviewAction(icon: ImageVector, label: String, enabled: Boolean = true, onClick: () -> Unit) {
    Column(
        Modifier.clip(RoundedCornerShape(14.dp)).clickable(enabled = enabled, onClick = onClick).padding(horizontal = 12.dp, vertical = 6.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Icon(icon, label, tint = if (enabled) Text1 else Text3)
        Spacer(Modifier.height(4.dp))
        Text(label, color = if (enabled) Text1 else Text3, fontSize = 11.5.sp)
    }
}
@Composable
fun ZoomableImage(item: Item, onTap: () -> Unit = {}) {
    var bitmap by remember(item.id) { mutableStateOf<ImageBitmap?>(null) }
    var failed by remember(item.id) { mutableStateOf<String?>(null) }
    var scale by remember(item.id) { mutableFloatStateOf(1f) }
    var offset by remember(item.id) { mutableStateOf(Offset.Zero) }

    LaunchedEffect(item.id) {
        try {
            val url = Bridge.streamUrl(item.id)
            bitmap = withContext(Dispatchers.IO) {
                val conn = URL(url).openConnection() as HttpURLConnection
                conn.connectTimeout = 15000
                conn.readTimeout = 300000
                val bytes = conn.inputStream.use { it.readBytes() }
                conn.disconnect()
                val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
                var sample = 1
                while (bounds.outWidth / sample > 4096 || bounds.outHeight / sample > 4096) sample *= 2
                BitmapFactory.decodeByteArray(bytes, 0, bytes.size, BitmapFactory.Options().apply { inSampleSize = sample })
                    ?.asImageBitmap()
            }
            if (bitmap == null) failed = "This image format can't be shown"
        } catch (e: Exception) {
            failed = e.message ?: "Could not load the image"
        }
    }

    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
        val bmp = bitmap
        when {
            bmp != null -> Image(
                bmp,
                contentDescription = item.name,
                contentScale = ContentScale.Fit,
                modifier = Modifier.fillMaxSize()
                    .pointerInput(item.id) {
                        detectTapGestures(onTap = { onTap() }, onDoubleTap = {
                            if (scale > 1.05f) { scale = 1f; offset = Offset.Zero } else scale = 2.5f
                        })
                    }
                    .pointerInput(item.id) {
                        detectTransformGestures { _, pan, zoom, _ ->
                            scale = (scale * zoom).coerceIn(1f, 8f)
                            offset = if (scale <= 1f) Offset.Zero else offset + pan
                        }
                    }
                    .graphicsLayer(scaleX = scale, scaleY = scale, translationX = offset.x, translationY = offset.y),
            )
            failed != null -> Text(failed!!, color = Text2, modifier = Modifier.padding(32.dp), textAlign = TextAlign.Center)
            else -> Column(horizontalAlignment = Alignment.CenterHorizontally) {
                CircularProgressIndicator(color = Accent)
                Spacer(Modifier.height(12.dp))
                Text("Loading from your Telegram...", color = Text2)
            }
        }
    }
}

@Composable
fun MediaPlayerView(item: Item) {
    val context = LocalContext.current
    var error by remember(item.id) { mutableStateOf<String?>(null) }
    var preparing by remember(item.id) { mutableStateOf(true) }
    val player = remember(item.id) {
        val load = DefaultLoadControl.Builder()
            .setBufferDurationsMs(15_000, 90_000, 1_500, 3_000)
            .build()
        ExoPlayer.Builder(context).setLoadControl(load).build()
    }

    DisposableEffect(player) {
        val listener = object : Player.Listener {
            override fun onPlaybackStateChanged(state: Int) {
                preparing = state == Player.STATE_BUFFERING || state == Player.STATE_IDLE
            }

            override fun onPlayerError(e: PlaybackException) {
                preparing = false
                error = when (e.errorCode) {
                    PlaybackException.ERROR_CODE_DECODER_INIT_FAILED,
                    PlaybackException.ERROR_CODE_DECODING_FORMAT_UNSUPPORTED,
                    PlaybackException.ERROR_CODE_DECODING_FORMAT_EXCEEDS_CAPABILITIES,
                    PlaybackException.ERROR_CODE_PARSING_CONTAINER_UNSUPPORTED,
                    -> "This phone can't decode this file. Use Open with another app (VLC plays almost everything)."
                    else -> "Couldn't stream this from Telegram. Check your connection and try again."
                }
            }
        }
        player.addListener(listener)
        onDispose {
            player.removeListener(listener)
            player.release()
        }
    }

    LaunchedEffect(item.id) {
        try {
            player.setMediaItem(MediaItem.fromUri(Bridge.streamUrl(item.id)))
            player.playWhenReady = true
            player.prepare()
        } catch (e: Exception) {
            preparing = false
            error = e.message
        }
    }

    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
        if (error == null) {
            AndroidView(
                factory = { ctx ->
                    PlayerView(ctx).apply {
                        this.player = player
                        setShowBuffering(PlayerView.SHOW_BUFFERING_NEVER)
                        if (item.kind == "music") {
                            controllerShowTimeoutMs = 0
                            controllerHideOnTouch = false
                        }
                    }
                },
                onRelease = { it.player = null },
                modifier = Modifier.fillMaxSize(),
            )
        }
        if (item.kind == "music" && error == null) {
            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                KindBadge("music", 120)
                Spacer(Modifier.height(14.dp))
                Text(item.name, color = Text1, fontWeight = FontWeight.SemiBold, textAlign = TextAlign.Center,
                    modifier = Modifier.padding(horizontal = 32.dp))
            }
        }
        if (preparing && error == null) {
            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                CircularProgressIndicator(color = Accent, modifier = Modifier.size(28.dp))
                Spacer(Modifier.height(8.dp))
                Text("Streaming from your Telegram...", color = Text2, fontSize = 13.sp)
            }
        }
        error?.let { Text(it, color = Text2, textAlign = TextAlign.Center, modifier = Modifier.padding(32.dp)) }
    }
}

@Composable
fun PdfViewer(item: Item, onTap: () -> Unit = {}) {
    val context = LocalContext.current
    var pages by remember(item.id) { mutableStateOf<List<ImageBitmap>>(emptyList()) }
    var failed by remember(item.id) { mutableStateOf<String?>(null) }

    LaunchedEffect(item.id) {
        try {
            val url = Bridge.streamUrl(item.id)
            pages = withContext(Dispatchers.IO) {
                val file = java.io.File(context.cacheDir, "preview_pdf_${item.id}.pdf")
                if (!file.exists() || file.length() != item.size) {
                    val conn = URL(url).openConnection() as HttpURLConnection
                    conn.connectTimeout = 15000
                    conn.readTimeout = 300000
                    conn.inputStream.use { inp -> file.outputStream().use { out -> inp.copyTo(out) } }
                    conn.disconnect()
                }
                val rendered = mutableListOf<ImageBitmap>()
                ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_ONLY).use { pfd ->
                    PdfRenderer(pfd).use { renderer ->
                        val count = renderer.pageCount.coerceAtMost(80)
                        for (i in 0 until count) {
                            renderer.openPage(i).use { page ->
                                val scale = (1440f / page.width.coerceAtLeast(1)).coerceIn(1f, 2.5f)
                                val w = (page.width * scale).toInt().coerceAtLeast(1)
                                val h = (page.height * scale).toInt().coerceAtLeast(1)
                                val bmp = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
                                bmp.eraseColor(android.graphics.Color.WHITE)
                                page.render(bmp, null, null, PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY)
                                rendered += bmp.asImageBitmap()
                            }
                        }
                    }
                }
                rendered
            }
            if (pages.isEmpty()) failed = "This PDF has no readable pages."
        } catch (e: Exception) {
            failed = e.message ?: "Could not open PDF"
        }
    }

    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
        when {
            pages.isNotEmpty() -> LazyColumn(
                Modifier.fillMaxSize().clickable(onClick = onTap).padding(top = 84.dp, bottom = 84.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                items(pages.size) { idx ->
                    Image(
                        pages[idx],
                        contentDescription = "Page ${idx + 1}",
                        contentScale = ContentScale.FillWidth,
                        modifier = Modifier.fillMaxWidth().padding(horizontal = 8.dp),
                    )
                }
            }
            failed != null -> Text(failed!!, color = Text2, modifier = Modifier.padding(32.dp), textAlign = TextAlign.Center)
            else -> Column(horizontalAlignment = Alignment.CenterHorizontally) {
                CircularProgressIndicator(color = Accent)
                Spacer(Modifier.height(12.dp))
                Text("Loading PDF from your Telegram...", color = Text2)
            }
        }
    }
}

@Composable
fun TextViewer(item: Item) {
    var content by remember(item.id) { mutableStateOf<String?>(null) }
    var failed by remember(item.id) { mutableStateOf<String?>(null) }

    LaunchedEffect(item.id) {
        try {
            val url = Bridge.streamUrl(item.id)
            content = withContext(Dispatchers.IO) {
                val conn = URL(url).openConnection() as HttpURLConnection
                conn.connectTimeout = 15000
                conn.readTimeout = 120000
                conn.setRequestProperty("Range", "bytes=0-${TEXT_LIMIT - 1}")
                val bytes = conn.inputStream.use { it.readBytes() }
                conn.disconnect()
                val text = bytes.toString(Charsets.UTF_8)
                if (item.size > bytes.size) "$text\n\n[Showing first ${humanSize(bytes.size.toLong())} of ${humanSize(item.size)}]"
                else text
            }
        } catch (e: Exception) {
            failed = e.message ?: "Could not load document"
        }
    }

    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
        val text = content
        when {
            text != null -> Box(
                Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(start = 16.dp, end = 16.dp, top = 88.dp, bottom = 92.dp),
            ) {
                Text(text, color = Text1, fontFamily = FontFamily.Monospace, fontSize = 13.sp, lineHeight = 19.sp)
            }
            failed != null -> Text(failed!!, color = Text2, modifier = Modifier.padding(32.dp), textAlign = TextAlign.Center)
            else -> Column(horizontalAlignment = Alignment.CenterHorizontally) {
                CircularProgressIndicator(color = Accent)
                Spacer(Modifier.height(12.dp))
                Text("Loading document...", color = Text2)
            }
        }
    }
}
