package app.tdrive

import android.content.ActivityNotFoundException
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import android.widget.Toast
import androidx.core.content.FileProvider
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import java.io.File

/** Smoothed transfer speed in bytes per second, from repeated readings of how many bytes are done. */
class Rate {
    private var lastAt = 0L
    private var lastBytes = 0L
    private var smooth = 0.0

    fun sample(bytes: Long): Long {
        val now = android.os.SystemClock.elapsedRealtime()
        if (lastAt == 0L || bytes < lastBytes) {
            lastAt = now
            lastBytes = bytes
            return smooth.toLong()
        }
        val ms = now - lastAt
        if (ms < 500) return smooth.toLong()
        val instant = (bytes - lastBytes) * 1000.0 / ms
        smooth = if (smooth == 0.0) instant else smooth * 0.6 + instant * 0.4
        lastAt = now
        lastBytes = bytes
        return smooth.toLong()
    }
}

/** "12.4 MB of 118.0 MB · 1.3 MB/s · 10%" */
fun progressLine(done: Long, total: Long, bytesPerSecond: Long): String = buildString {
    append(humanSize(done))
    if (total > 0) append(" of ${humanSize(total)}")
    if (bytesPerSecond > 0) append("  ·  ${humanSize(bytesPerSecond)}/s")
    if (total > 0) append("  ·  ${(100 * done / total).coerceIn(0, 100)}%")
}

object Transfers {
    private fun openDir(context: Context) = File(context.cacheDir, "open").apply { mkdirs() }

    suspend fun fetch(context: Context, item: Item, onProgress: (done: Long, total: Long, bytesPerSecond: Long) -> Unit): File {
        val dest = File(openDir(context), item.name)
        if (dest.exists() && dest.length() == item.size) return dest
        val jobId = Bridge.download(item.id, dest.absolutePath)
        val rate = Rate()
        while (true) {
            val state = Bridge.job(jobId)
            if (state.total > 0) onProgress(state.done, state.total, rate.sample(state.done))
            when (state.state) {
                "done" -> return dest
                "failed", "cancelled", "missing" -> throw BridgeError(state.error.ifBlank { "Download failed" })
            }
            delay(250)
        }
    }

    suspend fun saveToDownloads(context: Context, file: File, mime: String): String = withContext(Dispatchers.IO) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            val values = ContentValues().apply {
                put(MediaStore.Downloads.DISPLAY_NAME, file.name)
                put(MediaStore.Downloads.MIME_TYPE, mime.ifBlank { "application/octet-stream" })
                put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/TDrive")
            }
            val uri = context.contentResolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)
                ?: throw BridgeError("Could not save to Downloads")
            context.contentResolver.openOutputStream(uri)!!.use { out -> file.inputStream().use { it.copyTo(out) } }
            "Downloads/TDrive"
        } else {
            val dir = File(context.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS), "TDrive").apply { mkdirs() }
            file.copyTo(File(dir, file.name), overwrite = true)
            dir.absolutePath
        }
    }

    fun mimeFor(name: String, mime: String): String {
        if (mime.isNotBlank() && mime != "application/octet-stream") return mime
        val ext = name.substringAfterLast('.', "").lowercase()
        return android.webkit.MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext) ?: when (ext) {
            "docx" -> "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            "xlsx" -> "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            "pptx" -> "application/vnd.openxmlformats-officedocument.presentationml.presentation"
            "doc" -> "application/msword"
            "xls" -> "application/vnd.ms-excel"
            "ppt" -> "application/vnd.ms-powerpoint"
            else -> "*/*"
        }
    }

    fun openWith(context: Context, file: File, mime: String) {
        val uri = FileProvider.getUriForFile(context, "app.tdrive.files", file)
        val intent = Intent(Intent.ACTION_VIEW)
            .setDataAndType(uri, mimeFor(file.name, mime))
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        try {
            context.startActivity(Intent.createChooser(intent, "Open with").addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        } catch (e: ActivityNotFoundException) {
            Toast.makeText(context, "No app can open this file", Toast.LENGTH_SHORT).show()
        }
    }

    fun share(context: Context, file: File, mime: String) {
        val uri = FileProvider.getUriForFile(context, "app.tdrive.files", file)
        val intent = Intent(Intent.ACTION_SEND)
            .setType(mimeFor(file.name, mime).let { if (it == "*/*") "application/octet-stream" else it })
            .putExtra(Intent.EXTRA_STREAM, uri)
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        context.startActivity(Intent.createChooser(intent, "Share").addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    }
}
