package app.tdrive

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.media.MediaMetadataRetriever
import android.net.Uri
import android.os.Build
import android.os.IBinder
import android.provider.OpenableColumns
import androidx.core.app.NotificationCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import java.io.File
import java.util.concurrent.atomic.AtomicLong

data class UploadTask(
    val id: Long,
    val uri: Uri,
    val name: String,
    val size: Long,
    val folderId: Int? = null,
    val folderPath: String? = null,
    val backupKey: String? = null,
    val mime: String = "",
    val state: String = "waiting",
    val progress: Float = 0f,
    val error: String = "",
    val speed: Long = 0,
) {
    val doneBytes: Long get() = (size * progress).toLong()
}

data class QueueSummary(val active: Int, val waiting: Int, val current: UploadTask?, val fraction: Float,
                        val doneBytes: Long = 0, val totalBytes: Long = 0, val speed: Long = 0)

object Uploader {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val ids = AtomicLong(1)
    private val lock = Mutex()
    private val _tasks = MutableStateFlow<List<UploadTask>>(emptyList())
    val tasks: StateFlow<List<UploadTask>> = _tasks.asStateFlow()
    private val _finished = MutableStateFlow(0)
    val finished: StateFlow<Int> = _finished.asStateFlow()
    private val running = java.util.concurrent.atomic.AtomicInteger(0)
    private const val PARALLEL = 2

    fun summary(list: List<UploadTask>): QueueSummary? {
        val open = list.filter { it.state == "waiting" || it.state == "uploading" }
        if (open.isEmpty()) return null
        val current = open.firstOrNull { it.state == "uploading" } ?: open.first()
        val total = open.sumOf { it.size.coerceAtLeast(1) }.toFloat()
        val done = open.sumOf { (it.size.coerceAtLeast(1) * it.progress).toLong() }.toFloat()
        return QueueSummary(open.count { it.state == "uploading" }, open.count { it.state == "waiting" }, current, done / total,
            open.sumOf { it.doneBytes }, open.sumOf { it.size }, open.filter { it.state == "uploading" }.sumOf { it.speed })
    }

    fun nameOf(context: Context, uri: Uri): Pair<String, Long> {
        var name = "file_${System.currentTimeMillis()}"
        var size = 0L
        context.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)?.use { c ->
            if (c.moveToFirst()) {
                c.getColumnIndex(OpenableColumns.DISPLAY_NAME).takeIf { it >= 0 && !c.isNull(it) }?.let { name = c.getString(it) }
                c.getColumnIndex(OpenableColumns.SIZE).takeIf { it >= 0 && !c.isNull(it) }?.let { size = c.getLong(it) }
            }
        }
        return name.replace(Regex("[/\\\\]"), "_") to size
    }

    fun enqueueUris(context: Context, uris: List<Uri>, folderId: Int) {
        scope.launch {
            val tasks = uris.map { uri ->
                val (name, size) = nameOf(context, uri)
                UploadTask(ids.getAndIncrement(), uri, name, size, folderId = folderId, mime = context.contentResolver.getType(uri).orEmpty())
            }
            add(context, tasks)
        }
    }

    fun enqueueTree(context: Context, tree: Uri, basePath: String, onCount: (String, Int) -> Unit) {
        scope.launch {
            val resolver = context.contentResolver
            val rootDoc = android.provider.DocumentsContract.getTreeDocumentId(tree)
            val cols = arrayOf(
                android.provider.DocumentsContract.Document.COLUMN_DOCUMENT_ID,
                android.provider.DocumentsContract.Document.COLUMN_DISPLAY_NAME,
                android.provider.DocumentsContract.Document.COLUMN_MIME_TYPE,
                android.provider.DocumentsContract.Document.COLUMN_SIZE,
            )
            var rootName = "Folder"
            resolver.query(android.provider.DocumentsContract.buildDocumentUriUsingTree(tree, rootDoc), cols, null, null, null)?.use { c ->
                if (c.moveToFirst()) rootName = c.getString(1) ?: rootName
            }
            rootName = rootName.replace("/", " ")
            val base = basePath.trimEnd('/') + "/" + rootName
            val tasks = mutableListOf<UploadTask>()
            val pending = ArrayDeque(listOf(rootDoc to base))
            while (pending.isNotEmpty()) {
                val (doc, path) = pending.removeFirst()
                val children = android.provider.DocumentsContract.buildChildDocumentsUriUsingTree(tree, doc)
                var empty = true
                resolver.query(children, cols, null, null, null)?.use { c ->
                    while (c.moveToNext()) {
                        empty = false
                        val id = c.getString(0)
                        val name = (c.getString(1) ?: "file").replace("/", " ")
                        val mime = c.getString(2).orEmpty()
                        if (mime == android.provider.DocumentsContract.Document.MIME_TYPE_DIR) {
                            pending.add(id to "$path/$name")
                        } else {
                            tasks += newTask(android.provider.DocumentsContract.buildDocumentUriUsingTree(tree, id), name,
                                if (c.isNull(3)) 0 else c.getLong(3), path, mime = mime)
                        }
                    }
                }
                if (empty) try { Bridge.mkdirs(path) } catch (_: Exception) { }
            }
            withContext(Dispatchers.Main) { onCount(rootName, tasks.size) }
            add(context, tasks)
        }
    }

    fun newTask(uri: Uri, name: String, size: Long, folderPath: String, backupKey: String? = null, mime: String = "") =
        UploadTask(ids.getAndIncrement(), uri, name, size, folderPath = folderPath, backupKey = backupKey, mime = mime)

    fun isQueued(key: String): Boolean = _tasks.value.any { it.backupKey == key && it.state != "failed" }

    fun add(context: Context, tasks: List<UploadTask>) {
        if (tasks.isEmpty()) return
        _tasks.update { old -> old.filter { it.state != "done" || old.size < 400 } + tasks }
        start(context.applicationContext)
    }

    fun retryFailed(context: Context) {
        _tasks.update { list -> list.map { if (it.state == "failed") it.copy(state = "waiting", progress = 0f, error = "") else it } }
        start(context.applicationContext)
    }

    fun clearFinished() {
        _tasks.update { list -> list.filter { it.state == "waiting" || it.state == "uploading" } }
    }

    fun cancelWaiting() {
        _tasks.update { list -> list.filter { it.state != "waiting" } }
    }

    private fun set(id: Long, change: (UploadTask) -> UploadTask) {
        _tasks.update { list -> list.map { if (it.id == id) change(it) else it } }
    }

    private fun start(context: Context) {
        UploadService.start(context)
        scope.launch {
            lock.withLock {
                if (running.get() > 0) return@withLock
                running.set(PARALLEL)
                repeat(PARALLEL) { scope.launch { work(context) } }
            }
        }
    }

    private suspend fun next(): UploadTask? = lock.withLock {
        val task = _tasks.value.firstOrNull { it.state == "waiting" } ?: return@withLock null
        set(task.id) { it.copy(state = "uploading", progress = 0f) }
        task
    }

    private suspend fun work(context: Context) {
        while (true) {
            val task = next() ?: break
            try {
                upload(context, task)
                set(task.id) { it.copy(state = "done", progress = 1f, speed = 0) }
                task.backupKey?.let { PhoneBackup.markDone(context, it) }
            } catch (e: Exception) {
                set(task.id) { it.copy(state = "failed", error = e.message ?: "Upload failed") }
            }
        }
        val last = lock.withLock { running.decrementAndGet() == 0 }
        if (!last) return
        if (_tasks.value.any { it.state == "waiting" }) {
            start(context)
            return
        }
        try { Bridge.backup() } catch (_: Exception) { }
        _finished.update { it + 1 }
        UploadService.stop(context)
    }

    private suspend fun upload(context: Context, task: UploadTask) {
        val dir = File(context.cacheDir, "upload/${task.id}").apply { mkdirs() }
        val file = File(dir, task.name)
        try {
            withContext(Dispatchers.IO) {
                context.contentResolver.openInputStream(task.uri)?.use { inp -> file.outputStream().use { out -> inp.copyTo(out, 256 * 1024) } }
                    ?: throw BridgeError("Could not read ${task.name}")
            }
            val thumb = makeThumbnail(context, task, file, dir)
            val folder = task.folderId ?: Bridge.mkdirs(task.folderPath ?: "/")
            val jobId = Bridge.upload(file.absolutePath, folder, thumb?.absolutePath.orEmpty())
            val rate = Rate()
            while (true) {
                val state = Bridge.job(jobId)
                if (state.total > 0) {
                    val speed = rate.sample(state.done)
                    set(task.id) { it.copy(progress = state.done.toFloat() / state.total, speed = speed) }
                }
                when (state.state) {
                    "done" -> return
                    "failed", "cancelled", "missing" -> throw BridgeError(state.error.ifBlank { "Upload failed" })
                }
                delay(300)
            }
        } finally {
            file.delete()
            dir.delete()
        }
    }

    private fun makeThumbnail(context: Context, task: UploadTask, file: File, dir: File): File? {
        val mime = task.mime.ifBlank { context.contentResolver.getType(task.uri).orEmpty() }
        val name = task.name.lowercase()
        val isImage = mime.startsWith("image/") || listOf(".jpg", ".jpeg", ".png", ".webp", ".heic", ".gif").any { name.endsWith(it) }
        val isVideo = mime.startsWith("video/") || listOf(".mp4", ".mkv", ".mov", ".webm", ".3gp").any { name.endsWith(it) }
        val bitmap: Bitmap = try {
            when {
                isImage -> {
                    val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                    BitmapFactory.decodeFile(file.absolutePath, bounds)
                    var sample = 1
                    while (maxOf(bounds.outWidth, bounds.outHeight) / (sample * 2) >= 360) sample *= 2
                    BitmapFactory.decodeFile(file.absolutePath, BitmapFactory.Options().apply { inSampleSize = sample })
                }
                isVideo -> MediaMetadataRetriever().run {
                    try { setDataSource(file.absolutePath); getFrameAtTime(1_000_000) } finally { release() }
                }
                else -> null
            }
        } catch (e: Exception) {
            null
        } ?: return null
        val scale = 360f / maxOf(bitmap.width, bitmap.height)
        val scaled = if (scale < 1f) Bitmap.createScaledBitmap(bitmap, (bitmap.width * scale).toInt(), (bitmap.height * scale).toInt(), true) else bitmap
        val out = File(dir.parentFile, "${task.id}.thumb.jpg")
        out.outputStream().use { scaled.compress(Bitmap.CompressFormat.JPEG, 82, it) }
        return out
    }
}

class UploadService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf()
            return START_NOT_STICKY
        }
        val notification = build(null)
        if (Build.VERSION.SDK_INT >= 29) startForeground(ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
        else startForeground(ID, notification)
        scope.launch {
            Uploader.tasks.collect { list ->
                val s = Uploader.summary(list)
                getSystemService(NotificationManager::class.java).notify(ID, build(s))
            }
        }
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        scope.coroutineContext[Job]?.cancel()
        super.onDestroy()
    }

    private fun build(s: QueueSummary?): Notification {
        val nm = getSystemService(NotificationManager::class.java)
        if (Build.VERSION.SDK_INT >= 26 && nm.getNotificationChannel(CHANNEL) == null) {
            nm.createNotificationChannel(NotificationChannel(CHANNEL, "Uploads", NotificationManager.IMPORTANCE_LOW))
        }
        val open = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
        val left = s?.let { it.active + it.waiting } ?: 0
        return NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(android.R.drawable.stat_sys_upload)
            .setContentTitle(if (left > 0) "Uploading $left file${if (left == 1) "" else "s"} to TDrive" else "TDrive")
            .setContentText(s?.let { progressLine(it.doneBytes, it.totalBytes, it.speed) } ?: "Preparing upload")
            .setSubText(s?.current?.name)
            .setProgress(1000, ((s?.fraction ?: 0f) * 1000).toInt(), s == null)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setContentIntent(open)
            .build()
    }

    companion object {
        private const val CHANNEL = "uploads"
        private const val ID = 7
        private const val ACTION_STOP = "stop"

        fun start(context: Context) {
            val intent = Intent(context, UploadService::class.java)
            try {
                if (Build.VERSION.SDK_INT >= 26) context.startForegroundService(intent) else context.startService(intent)
            } catch (_: Exception) {
            }
        }

        fun stop(context: Context) {
            try { context.startService(Intent(context, UploadService::class.java).setAction(ACTION_STOP)) } catch (_: Exception) { }
        }
    }
}
