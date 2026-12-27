package app.tdrive

import android.Manifest
import android.content.ContentUris
import android.content.Context
import android.content.pm.PackageManager
import android.database.ContentObserver
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.provider.MediaStore
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

data class Album(val id: String, val name: String, val count: Int, val coverUri: Uri?)

data class BackupStatus(
    val enabled: Boolean, val albums: Set<String>, val videos: Boolean, val wifiOnly: Boolean, val left: Int, val backedUp: Int,
    val restoring: Boolean = false, val restoreDone: Int = 0, val restoreTotal: Int = 0, val restoreNote: String = "",
)

object PhoneBackup {
    private const val PREFS = "backup"
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val _status = MutableStateFlow(BackupStatus(false, emptySet(), true, false, 0, 0))
    val status: StateFlow<BackupStatus> = _status.asStateFlow()
    private var done: MutableSet<String>? = null
    private var observer: ContentObserver? = null

    fun permissions(): Array<String> =
        if (Build.VERSION.SDK_INT >= 33) arrayOf(Manifest.permission.READ_MEDIA_IMAGES, Manifest.permission.READ_MEDIA_VIDEO)
        else arrayOf(Manifest.permission.READ_EXTERNAL_STORAGE)

    fun hasPermission(context: Context): Boolean {
        val granted = { p: String -> context.checkSelfPermission(p) == PackageManager.PERMISSION_GRANTED }
        return permissions().any(granted) ||
            (Build.VERSION.SDK_INT >= 34 && granted(Manifest.permission.READ_MEDIA_VISUAL_USER_SELECTED))
    }

    private fun prefs(context: Context) = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    private fun doneFile(context: Context) = File(context.filesDir, "backed_up.txt")

    private fun doneSet(context: Context): MutableSet<String> = synchronized(this) {
        done ?: (if (doneFile(context).exists()) doneFile(context).readLines().filter { it.isNotBlank() }.toMutableSet() else mutableSetOf())
            .also { done = it }
    }

    fun markDone(context: Context, key: String) = synchronized(this) {
        if (doneSet(context).add(key)) doneFile(context).appendText(key + "\n")
        _status.value = _status.value.copy(left = (_status.value.left - 1).coerceAtLeast(0), backedUp = doneSet(context).size)
    }

    private fun remember(context: Context, key: String) = synchronized(this) {
        if (doneSet(context).add(key)) doneFile(context).appendText(key + "\n")
    }

    private val VIDEO_EXTS = setOf("mp4", "mov", "m4v", "3gp", "mkv", "webm", "avi")

    fun restore(context: Context) {
        val app = context.applicationContext
        if (_status.value.restoring) return
        scope.launch {
            _status.value = _status.value.copy(restoring = true, restoreDone = 0, restoreTotal = 0, restoreNote = "Finding your backed-up photos...")
            var failed = 0
            try {
                if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) throw BridgeError("Restoring needs Android 10 or newer")
                val onPhone = mutableSetOf<String>()
                app.contentResolver.query(mediaUri(), arrayOf(MediaStore.MediaColumns.DISPLAY_NAME, MediaStore.MediaColumns.SIZE),
                    selection(true), null, null)?.use { c ->
                    while (c.moveToNext()) onPhone += "${c.getString(0)}:${c.getLong(1)}"
                }
                val missing = Bridge.backupFiles().filter { "${it.name}:${it.size}" !in onPhone }
                _status.value = _status.value.copy(restoreTotal = missing.size,
                    restoreNote = if (missing.isEmpty()) "Everything in Phone backup is already on this phone" else "")
                for ((i, item) in missing.withIndex()) {
                    _status.value = _status.value.copy(restoreDone = i, restoreNote = "Restoring ${item.name}")
                    try {
                        val file = Transfers.fetch(app, item) { _, _, _ -> }
                        val ext = item.name.substringAfterLast('.', "").lowercase()
                        val video = ext in VIDEO_EXTS
                        val collection = if (video) MediaStore.Video.Media.EXTERNAL_CONTENT_URI else MediaStore.Images.Media.EXTERNAL_CONTENT_URI
                        val album = (item.location ?: "Restored").replace("/", " ").trim().ifBlank { "Restored" }
                        val values = android.content.ContentValues().apply {
                            put(MediaStore.MediaColumns.DISPLAY_NAME, item.name)
                            put(MediaStore.MediaColumns.MIME_TYPE, Transfers.mimeFor(item.name, ""))
                            put(MediaStore.MediaColumns.RELATIVE_PATH, (if (video) "Movies" else "Pictures") + "/TDrive restore/" + album)
                            put(MediaStore.MediaColumns.IS_PENDING, 1)
                        }
                        val uri = app.contentResolver.insert(collection, values) ?: throw BridgeError("Could not save ${item.name}")
                        try {
                            app.contentResolver.openOutputStream(uri)!!.use { out -> file.inputStream().use { it.copyTo(out) } }
                            app.contentResolver.update(uri, android.content.ContentValues().apply { put(MediaStore.MediaColumns.IS_PENDING, 0) }, null, null)
                            remember(app, "${ContentUris.parseId(uri)}:${file.length()}")
                        } catch (e: Exception) {
                            app.contentResolver.delete(uri, null, null)
                            throw e
                        } finally {
                            file.delete()
                        }
                    } catch (_: Exception) {
                        failed++
                    }
                }
                if (missing.isNotEmpty()) {
                    _status.value = _status.value.copy(restoreDone = missing.size, restoreNote =
                        if (failed == 0) "Restored ${missing.size} item${if (missing.size == 1) "" else "s"} to Pictures / TDrive restore"
                        else "Restored ${missing.size - failed} of ${missing.size}. Tap Restore again to retry the rest.")
                }
            } catch (e: Exception) {
                _status.value = _status.value.copy(restoreNote = e.message ?: "Restore failed")
            } finally {
                _status.value = _status.value.copy(restoring = false)
            }
        }
    }

    fun load(context: Context) {
        val p = prefs(context)
        _status.value = _status.value.copy(
            enabled = p.getBoolean("enabled", false), albums = p.getStringSet("albums", emptySet()) ?: emptySet(),
            videos = p.getBoolean("videos", true), wifiOnly = p.getBoolean("wifi", false), backedUp = doneSet(context).size,
        )
    }

    fun update(context: Context, enabled: Boolean? = null, albums: Set<String>? = null, videos: Boolean? = null, wifiOnly: Boolean? = null) {
        prefs(context).edit().apply {
            enabled?.let { putBoolean("enabled", it) }
            albums?.let { putStringSet("albums", it) }
            videos?.let { putBoolean("videos", it) }
            wifiOnly?.let { putBoolean("wifi", it) }
        }.apply()
        load(context)
        if (_status.value.enabled) scan(context) else Uploader.cancelWaiting()
    }

    private fun mediaUri(): Uri = MediaStore.Files.getContentUri("external")

    private fun selection(videos: Boolean): String {
        val types = if (videos) "${MediaStore.Files.FileColumns.MEDIA_TYPE_IMAGE},${MediaStore.Files.FileColumns.MEDIA_TYPE_VIDEO}"
        else "${MediaStore.Files.FileColumns.MEDIA_TYPE_IMAGE}"
        return "${MediaStore.Files.FileColumns.MEDIA_TYPE} IN ($types)"
    }

    suspend fun albums(context: Context): List<Album> = withContext(Dispatchers.IO) {
        if (!hasPermission(context)) return@withContext emptyList()
        val found = LinkedHashMap<String, Album>()
        val cols = arrayOf(MediaStore.MediaColumns._ID, MediaStore.MediaColumns.BUCKET_ID, MediaStore.MediaColumns.BUCKET_DISPLAY_NAME,
            MediaStore.Files.FileColumns.MEDIA_TYPE)
        context.contentResolver.query(mediaUri(), cols, selection(true), null, "${MediaStore.MediaColumns.DATE_ADDED} DESC")?.use { c ->
            while (c.moveToNext()) {
                val bucket = c.getString(1) ?: continue
                val old = found[bucket]
                if (old != null) {
                    found[bucket] = old.copy(count = old.count + 1)
                } else {
                    val isVideo = c.getInt(3) == MediaStore.Files.FileColumns.MEDIA_TYPE_VIDEO
                    val base = if (isVideo) MediaStore.Video.Media.EXTERNAL_CONTENT_URI else MediaStore.Images.Media.EXTERNAL_CONTENT_URI
                    found[bucket] = Album(bucket, c.getString(2) ?: "Unnamed", 1, ContentUris.withAppendedId(base, c.getLong(0)))
                }
            }
        }
        found.values.sortedByDescending { it.count }
    }

    private fun onWifi(context: Context): Boolean {
        val cm = context.getSystemService(ConnectivityManager::class.java)
        val caps = cm.getNetworkCapabilities(cm.activeNetwork) ?: return false
        return caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED)
    }

    fun scan(context: Context) {
        val app = context.applicationContext
        scope.launch {
            val s = _status.value
            if (!s.enabled || s.albums.isEmpty() || !hasPermission(app)) return@launch
            if (s.wifiOnly && !onWifi(app)) return@launch
            val known = doneSet(app)
            val remote = try { Bridge.backedUpNames() } catch (_: Exception) { return@launch }
            val device = Build.MODEL.replace("/", " ").trim().ifBlank { "Phone" }
            val tasks = mutableListOf<UploadTask>()
            var left = 0
            val cols = arrayOf(MediaStore.MediaColumns._ID, MediaStore.MediaColumns.BUCKET_ID, MediaStore.MediaColumns.BUCKET_DISPLAY_NAME,
                MediaStore.MediaColumns.DISPLAY_NAME, MediaStore.MediaColumns.SIZE, MediaStore.Files.FileColumns.MEDIA_TYPE,
                MediaStore.MediaColumns.MIME_TYPE)
            app.contentResolver.query(mediaUri(), cols, selection(s.videos), null, "${MediaStore.MediaColumns.DATE_ADDED} ASC")?.use { c ->
                while (c.moveToNext()) {
                    val bucket = c.getString(1) ?: continue
                    if (bucket !in s.albums) continue
                    val id = c.getLong(0)
                    val size = c.getLong(4)
                    val key = "$id:$size"
                    if (key in known) continue
                    val displayName = c.getString(3) ?: "IMG_$id.jpg"
                    if ("$displayName:$size" in remote) {
                        remember(app, key)
                        continue
                    }
                    left++
                    if (Uploader.isQueued(key)) continue
                    val isVideo = c.getInt(5) == MediaStore.Files.FileColumns.MEDIA_TYPE_VIDEO
                    val base = if (isVideo) MediaStore.Video.Media.EXTERNAL_CONTENT_URI else MediaStore.Images.Media.EXTERNAL_CONTENT_URI
                    val album = (c.getString(2) ?: "Camera").replace("/", " ")
                    tasks += Uploader.newTask(
                        ContentUris.withAppendedId(base, id), displayName, size,
                        "/Phone backup/$device/$album", backupKey = key, mime = c.getString(6).orEmpty(),
                    )
                }
            }
            _status.value = _status.value.copy(left = left, backedUp = known.size)
            Uploader.add(app, tasks)
        }
    }

    fun watch(context: Context) {
        val app = context.applicationContext
        load(app)
        if (observer != null) return
        val handler = Handler(Looper.getMainLooper())
        val rescan = Runnable { scan(app) }
        observer = object : ContentObserver(handler) {
            override fun onChange(selfChange: Boolean) {
                handler.removeCallbacks(rescan)
                handler.postDelayed(rescan, 4000)
            }
        }
        app.contentResolver.registerContentObserver(mediaUri(), true, observer!!)
        scan(app)
    }
}

object SecretStore {
    private const val ALIAS = "tdrive-unlock"
    private const val PREFS = "unlock"

    private fun key(): SecretKey {
        val ks = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (ks.getKey(ALIAS, null) as? SecretKey)?.let { return it }
        val gen = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        gen.init(
            KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .build(),
        )
        return gen.generateKey()
    }

    fun save(context: Context, password: String) {
        try {
            val cipher = Cipher.getInstance("AES/GCM/NoPadding").apply { init(Cipher.ENCRYPT_MODE, key()) }
            val ct = cipher.doFinal(password.toByteArray(Charsets.UTF_8))
            context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
                .putString("iv", Base64.encodeToString(cipher.iv, Base64.NO_WRAP))
                .putString("ct", Base64.encodeToString(ct, Base64.NO_WRAP))
                .apply()
        } catch (_: Exception) {
        }
    }

    fun load(context: Context): String? {
        val p = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val iv = p.getString("iv", null) ?: return null
        val ct = p.getString("ct", null) ?: return null
        return try {
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, Base64.decode(iv, Base64.NO_WRAP)))
            String(cipher.doFinal(Base64.decode(ct, Base64.NO_WRAP)), Charsets.UTF_8)
        } catch (_: Exception) {
            null
        }
    }

    fun clear(context: Context) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().clear().apply()
    }
}
