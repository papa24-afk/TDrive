package app.tdrive

import android.app.Application
import android.content.Context
import com.chaquo.python.PyException
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject

class TDriveApp : Application() {
    override fun onCreate() {
        super.onCreate()
        if (!Python.isStarted()) Python.start(AndroidPlatform(this))
    }
}

data class Item(
    val id: Int,
    val name: String,
    val size: Long,
    val dir: Boolean,
    val modified: Double,
    val mime: String,
    val kind: String,
    val starred: Boolean,
    val broken: Boolean,
    val location: String?,
)

data class Crumb(val id: Int, val name: String)

data class FolderPage(val path: List<Crumb>, val items: List<Item>)

data class Usage(val used: Long, val files: Int, val categories: Map<String, Pair<Int, Long>>)

data class JobState(val state: String, val done: Long, val total: Long, val error: String)

data class ShareInfo(val token: String, val url: String, val expiresAt: Double, val name: String = "", val dir: Boolean = false)

class BridgeError(message: String) : Exception(message)

object Bridge {
    private val module: PyObject by lazy { Python.getInstance().getModule("tdrive_mobile") }

    private suspend fun <T> io(block: () -> T): T = withContext(Dispatchers.IO) {
        try {
            block()
        } catch (e: PyException) {
            val raw = e.message ?: "Something went wrong"
            val line = raw.lines().firstOrNull { it.isNotBlank() } ?: raw
            val text = line.substringAfter(": ", line).ifBlank { line }
            throw BridgeError(
                if (text.contains("TimeoutError", true)) "Timed out connecting to Telegram. Please try again."
                else text,
            )
        }
    }

    private fun call(name: String, vararg args: Any?): PyObject? = module.callAttr(name, *args)

    suspend fun callText(name: String, vararg args: Any?): String = io { call(name, *args)?.toString().orEmpty() }
    suspend fun callJson(name: String, vararg args: Any?): JSONObject = JSONObject(callText(name, *args))

    suspend fun init(context: Context): String = io {
        call("init", context.filesDir.absolutePath, context.applicationInfo.nativeLibraryDir).toString()
    }

    suspend fun status(): String = io { call("status").toString() }
    suspend fun setApi(id: String, hash: String) = io { call("set_api", id, hash); Unit }
    suspend fun sendCode(phone: String) = io { call("send_code", phone); Unit }
    suspend fun signInCode(code: String): String = io { call("sign_in_code", code).toString() }
    suspend fun signInPassword(password: String) = io { call("sign_in_password", password); Unit }
    suspend fun unlock(password: String): String = io { call("unlock", password).toString() }
    suspend fun createFresh(password: String): String = io { call("create_fresh", password).toString() }
    suspend fun refresh(): Boolean = io { call("refresh")?.toBoolean() ?: false }
    suspend fun logOut() = io { call("log_out"); Unit }

    suspend fun account(): JSONObject = io { JSONObject(call("account").toString()) }
    suspend fun diagnostics(): JSONObject = io { JSONObject(call("diagnostics").toString()) }

    suspend fun listFolder(id: Int): FolderPage = io {
        val json = JSONObject(call("list_folder", id).toString())
        val path = json.getJSONArray("path")
        FolderPage(
            (0 until path.length()).map { path.getJSONObject(it).let { c -> Crumb(c.getInt("id"), c.getString("name")) } },
            items(json),
        )
    }

    suspend fun listSection(section: String): List<Item> = io { items(JSONObject(call("list_section", section).toString())) }
    suspend fun search(query: String): List<Item> = io { items(JSONObject(call("search", query).toString())) }

    suspend fun usage(): Usage = io {
        val json = JSONObject(call("usage").toString())
        val cats = json.getJSONObject("categories")
        Usage(
            json.getLong("used"),
            json.getInt("files"),
            cats.keys().asSequence().associateWith { k ->
                cats.getJSONObject(k).let { Pair(it.getInt("count"), it.getLong("size")) }
            },
        )
    }

    suspend fun thumbnail(id: Int): ByteArray? = io { call("thumbnail", id)?.toJava(ByteArray::class.java) }
    suspend fun streamUrl(id: Int): String = io { call("stream_url", id).toString() }
    suspend fun backedUpNames(): Set<String> = io {
        val arr = org.json.JSONArray(call("backed_up_names").toString())
        (0 until arr.length()).map { arr.getString(it) }.toSet()
    }

    suspend fun backupFiles(): List<Item> = io {
        val arr = JSONObject(call("backup_files").toString()).getJSONArray("items")
        (0 until arr.length()).map { i ->
            val o = arr.getJSONObject(i)
            Item(o.getInt("id"), o.getString("name"), o.getLong("size"), false, 0.0, "", "", false, false, o.getString("album"))
        }
    }

    suspend fun officePreview(id: Int): String = io { call("office_preview", id).toString() }
    suspend fun download(id: Int, dest: String): Int = io { call("download", id, dest)!!.toInt() }
    suspend fun upload(path: String, parentId: Int, thumbPath: String = ""): Int =
        io { call("upload", path, parentId, thumbPath)!!.toInt() }
    suspend fun mkdir(parentId: Int, name: String): Int = io { call("mkdir", parentId, name)!!.toInt() }
    suspend fun mkdirs(path: String): Int = io { call("mkdirs", path)!!.toInt() }
    suspend fun flushJournal() = io { call("flush_journal"); Unit }
    suspend fun backup() = io { call("backup"); Unit }
    suspend fun cancel(jobId: Int) = io { call("cancel", jobId); Unit }

    suspend fun job(jobId: Int): JobState = io {
        val json = JSONObject(call("job_status", jobId).toString())
        JobState(json.optString("state"), json.optLong("done"), json.optLong("total"), json.optString("error"))
    }

    suspend fun shareLink(id: Int, minutes: Double = 5.0): ShareInfo = io {
        val json = JSONObject(call("share_link", id, minutes).toString())
        ShareInfo(json.getString("token"), json.getString("url"), json.getDouble("expires_at"))
    }

    suspend fun shareProgress(): Triple<Long, Long, String> = io {
        val json = JSONObject(call("share_progress").toString())
        Triple(json.optLong("done"), json.optLong("total"), json.optString("label"))
    }

    suspend fun setShareDuration(token: String, minutes: Double): Double = io {
        JSONObject(call("set_share_duration", token, minutes).toString()).getDouble("expires_at")
    }

    suspend fun extendShare(token: String): Double = io {
        JSONObject(call("extend_share", token).toString()).getDouble("expires_at")
    }

    suspend fun revokeShare(token: String) = io { call("revoke_share", token); Unit }

    suspend fun activeShares(): List<ShareInfo> = io {
        val arr = JSONObject(call("active_shares").toString()).getJSONArray("items")
        (0 until arr.length()).map { i ->
            val o = arr.getJSONObject(i)
            ShareInfo(o.getString("token"), o.getString("url"), o.getDouble("expires_at"), o.getString("name"), o.optBoolean("dir"))
        }
    }

    private fun items(json: JSONObject): List<Item> {
        val arr = json.getJSONArray("items")
        return (0 until arr.length()).map { i ->
            val o = arr.getJSONObject(i)
            Item(
                o.getInt("id"), o.getString("name"), o.getLong("size"), o.getBoolean("dir"), o.getDouble("modified"),
                o.optString("mime"), o.getString("kind"), o.optBoolean("starred"), o.optBoolean("broken"),
                if (o.has("location")) o.getString("location") else null,
            )
        }
    }
}
