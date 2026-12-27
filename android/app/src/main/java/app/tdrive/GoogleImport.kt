package app.tdrive

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.AddLink
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.filled.ChevronRight
import androidx.compose.material.icons.filled.ExpandMore
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CheckboxDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TriStateCheckbox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.state.ToggleableState
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject

data class DriveMeta(val id: String, val name: String, val mime: String, val size: Long) {
    val folder: Boolean get() = mime == "application/vnd.google-apps.folder"
    val googleKind: String? get() = when (mime) {
        "application/vnd.google-apps.document" -> "Google Doc, comes in as Word"
        "application/vnd.google-apps.spreadsheet" -> "Google Sheet, comes in as Excel"
        "application/vnd.google-apps.presentation" -> "Google Slides, comes in as PowerPoint"
        "application/vnd.google-apps.drawing" -> "Google Drawing, comes in as PDF"
        else -> null
    }

    fun json(): JSONObject = JSONObject().put("id", id).put("name", name).put("mimeType", mime).put("size", size.toString())

    companion object {
        fun of(o: JSONObject) = DriveMeta(o.getString("id"), o.optString("name"), o.optString("mimeType"), o.optLong("size", -1))
    }
}

data class DriveLink(val name: String, val folder: Boolean, val meta: DriveMeta, val service: String)

private val activePhases = listOf("scanning", "asking", "moving")

data class ImportStatus(
    val phase: String, val found: Int, val filesDone: Int, val filesTotal: Int, val bytes: Long, val current: String,
    val failed: List<String>, val error: String, val dest: String,
    val existing: Int = 0, val existingNames: List<String> = emptyList(), val skipped: Int = 0,
)

suspend fun Bridge.driveOpen(url: String): DriveLink = callJson("gdrive_open", url).let {
    DriveLink(it.getString("name"), it.getBoolean("folder"), DriveMeta.of(it.getJSONObject("meta")), it.optString("service"))
}

suspend fun Bridge.driveChildren(id: String): List<DriveMeta> {
    val arr = JSONArray(callText("gdrive_children", id))
    return (0 until arr.length()).map { DriveMeta.of(arr.getJSONObject(it)) }
}

suspend fun Bridge.driveImport(tree: JSONArray) { callText("gdrive_import", tree.toString()) }
suspend fun Bridge.driveAnswer(choice: String) { callText("gdrive_answer", choice) }
suspend fun Bridge.driveCancel() { callText("gdrive_cancel") }

suspend fun Bridge.driveStatus(): ImportStatus = callJson("gdrive_status").let { o ->
    val failed = o.optJSONArray("failed") ?: JSONArray()
    ImportStatus(
        o.optString("phase"), o.optInt("found"), o.optInt("files_done"), o.optInt("files_total"),
        o.optLong("bytes_done") + o.optLong("current_bytes"), o.optString("current"),
        (0 until failed.length()).map { failed.getJSONObject(it).let { f -> "${f.optString("name")}: ${f.optString("error")}" } },
        o.optString("error"), o.optString("dest", "Google Drive"),
        o.optInt("existing"), (o.optJSONArray("existing_names") ?: JSONArray()).let { a -> (0 until a.length()).map { a.getString(it) } },
        o.optInt("skipped_existing"),
    )
}

/** One row of the pick tree. Children are fetched from the service when the folder is first opened. */
class DriveNode(val meta: DriveMeta, val depth: Int, val parent: DriveNode?) {
    var children by mutableStateOf<List<DriveNode>?>(null)
    var expanded by mutableStateOf(false)
    var loading by mutableStateOf(false)
    var state by mutableStateOf(ToggleableState.On)

    fun visible(): List<DriveNode> = listOf(this) + if (expanded) children.orEmpty().flatMap { it.visible() } else emptyList()

    fun setAll(value: ToggleableState) {
        state = value
        children?.forEach { it.setAll(value) }
    }

    fun toggle() {
        setAll(if (state == ToggleableState.On) ToggleableState.Off else ToggleableState.On)
        var p = parent
        while (p != null) {
            val states = p.children.orEmpty().map { it.state }.toSet()
            p.state = if (states.size == 1 && ToggleableState.Indeterminate !in states) states.first() else ToggleableState.Indeterminate
            p = p.parent
        }
    }

    fun json(): JSONObject = JSONObject()
        .put("meta", meta.json())
        .put("state", when (state) { ToggleableState.On -> "all"; ToggleableState.Indeterminate -> "some"; else -> "none" })
        .put("children", JSONArray().apply { children?.forEach { put(it.json()) } })

    fun picked(): Pair<Int, Int> = when (state) {
        ToggleableState.On -> if (meta.folder) 1 to 0 else 0 to 1
        ToggleableState.Indeterminate -> children.orEmpty().map { it.picked() }.fold(0 to 0) { a, b -> (a.first + b.first) to (a.second + b.second) }
        else -> 0 to 0
    }
}

private val linkHosts = listOf("drive.google.com", "docs.google.com", "1drv.ms", "onedrive.live.com", "sharepoint.com", "icloud.com")

private fun looksLikeDriveLink(text: String) = linkHosts.any { text.contains(it, ignoreCase = true) }

@Composable
fun GoogleImportScreen(onBack: () -> Unit, onFinished: () -> Unit, toast: (String) -> Unit) {
    val scope = rememberCoroutineScope()
    val clipboard = LocalClipboardManager.current
    var link by remember {
        mutableStateOf(clipboard.getText()?.text?.trim()?.takeIf { looksLikeDriveLink(it) }.orEmpty())
    }
    var opening by remember { mutableStateOf(false) }
    var root by remember { mutableStateOf<DriveNode?>(null) }
    var rootName by remember { mutableStateOf("") }
    var status by remember { mutableStateOf<ImportStatus?>(null) }
    var tick by remember { mutableStateOf(0) }
    var speed by remember { mutableStateOf(0L) }

    LaunchedEffect(Unit) {
        val s = try { Bridge.driveStatus() } catch (_: Exception) { null }
        if (s != null && s.phase in activePhases) status = s
    }

    fun load(node: DriveNode) {
        if (node.children != null || node.loading) return
        node.loading = true
        scope.launch {
            try {
                val start = if (node.state == ToggleableState.Off) ToggleableState.Off else ToggleableState.On
                node.children = Bridge.driveChildren(node.meta.id).map { DriveNode(it, node.depth + 1, node).apply { state = start } }
            } catch (e: Exception) {
                node.expanded = false
                toast(e.message ?: "Couldn't open that folder")
            }
            node.loading = false
            tick++
        }
    }

    fun startImport(tree: JSONArray) {
        scope.launch {
            try {
                Bridge.driveImport(tree)
                status = Bridge.driveStatus()
            } catch (e: Exception) {
                toast(e.message ?: "Import failed")
            }
        }
    }

    fun open() {
        if (!looksLikeDriveLink(link)) {
            toast("Paste a Google Drive, OneDrive or iCloud link")
            return
        }
        opening = true
        scope.launch {
            try {
                val found = Bridge.driveOpen(link)
                rootName = found.name
                if (found.folder) {
                    val node = DriveNode(found.meta, 0, null)
                    node.expanded = true
                    root = node
                    load(node)
                } else {
                    startImport(JSONArray().put(DriveNode(found.meta, 0, null).json()))
                }
            } catch (e: Exception) {
                toast(e.message ?: "Couldn't open that link")
            }
            opening = false
        }
    }

    val running = status?.phase in activePhases
    LaunchedEffect(running) {
        if (!running) return@LaunchedEffect
        val rate = Rate()
        while (true) {
            val s = try { Bridge.driveStatus() } catch (_: Exception) { break }
            status = s
            speed = rate.sample(s.bytes)
            if (s.phase !in activePhases) {
                onFinished()
                break
            }
            delay(500)
        }
    }

    Column(Modifier.fillMaxSize().background(Bg)) {
        SubpageTopBar("Import from a link", onBack = {
            if (status != null && !running) { status = null; root = null } else onBack()
        })
        val s = status
        when {
            s != null -> ImportProgress(s, rootName, speed, onAnswer = { choice ->
                scope.launch { try { Bridge.driveAnswer(choice) } catch (e: Exception) { toast(e.message ?: "Something went wrong") } }
            }, onStop = { scope.launch { try { Bridge.driveCancel() } catch (_: Exception) { } } },
                onDone = { status = null; root = null; onBack() })
            root != null -> PickTree(root!!, rootName, tick, onExpand = { node ->
                node.expanded = !node.expanded
                if (node.expanded) load(node)
                tick++
            }, onToggle = { it.toggle(); tick++ }, onSelectAll = { all ->
                root!!.setAll(if (all) ToggleableState.On else ToggleableState.Off); tick++
            }, onImport = { startImport(JSONArray().put(root!!.json())) })
            else -> Column(Modifier.padding(horizontal = 20.dp, vertical = 8.dp)) {
                Text("Paste a link that is shared with \"Anyone with the link\". For a folder or album you choose what to copy. No sign-in is needed.\n\n" +
                    "Google Drive: folders and files. Docs, Sheets and Slides come in as Word, Excel and PowerPoint.\n" +
                    "OneDrive: folders and files, from personal, school and work accounts.\n" +
                    "iCloud: single iCloud Drive files, and Shared Albums with Public Website turned on.",
                    style = MaterialTheme.typography.bodyMedium, color = Text2)
                Spacer(Modifier.height(16.dp))
                OutlinedTextField(
                    value = link, onValueChange = { link = it }, singleLine = true,
                    placeholder = { Text("Google Drive, OneDrive or iCloud link") },
                    modifier = Modifier.fillMaxWidth(),
                    colors = OutlinedTextFieldDefaults.colors(focusedBorderColor = Accent, unfocusedBorderColor = Stroke, focusedTextColor = Text1, unfocusedTextColor = Text1),
                )
                Spacer(Modifier.height(16.dp))
                Button(
                    onClick = { open() }, enabled = !opening && link.isNotBlank(),
                    colors = ButtonDefaults.buttonColors(containerColor = Accent, contentColor = OnAccent),
                    modifier = Modifier.fillMaxWidth().height(48.dp),
                ) {
                    if (opening) CircularProgressIndicator(color = OnAccent, strokeWidth = 2.dp, modifier = Modifier.size(20.dp))
                    else Text("Open link")
                }
                Spacer(Modifier.height(12.dp))
                Text("Files go to a TDrive folder named after the service and show on your computer too. If a file is already " +
                    "there, TDrive asks before replacing it.", style = MaterialTheme.typography.bodySmall, color = Text3)
            }
        }
    }
}

@Composable
private fun PickTree(root: DriveNode, name: String, tick: Int, onExpand: (DriveNode) -> Unit, onToggle: (DriveNode) -> Unit,
                     onSelectAll: (Boolean) -> Unit, onImport: () -> Unit) {
    val rows = remember(tick, root) { root.visible() }
    val (folders, files) = remember(tick, root) { root.picked() }
    Column(Modifier.fillMaxSize()) {
        Text("Tick what you want. Tap a folder's arrow to choose inside it.", style = MaterialTheme.typography.bodyMedium,
            color = Text2, modifier = Modifier.padding(horizontal = 20.dp).padding(bottom = 8.dp))
        LazyColumn(Modifier.weight(1f), contentPadding = PaddingValues(bottom = 12.dp)) {
            items(rows, key = { it.meta.id + "@" + it.depth }) { node ->
                Row(
                    Modifier.fillMaxWidth().clickable { onToggle(node) }.padding(start = (8 + node.depth * 20).dp, end = 16.dp).height(52.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Box(Modifier.size(36.dp).clip(RoundedCornerShape(18.dp)).clickable(enabled = node.meta.folder) { onExpand(node) },
                        contentAlignment = Alignment.Center) {
                        when {
                            !node.meta.folder -> {}
                            node.loading -> CircularProgressIndicator(color = Accent, strokeWidth = 2.dp, modifier = Modifier.size(16.dp))
                            else -> Icon(if (node.expanded) Icons.Filled.ExpandMore else Icons.Filled.ChevronRight, "Open folder", tint = Text2)
                        }
                    }
                    TriStateCheckbox(state = node.state, onClick = { onToggle(node) },
                        colors = CheckboxDefaults.colors(checkedColor = Accent, uncheckedColor = Text2, checkmarkColor = OnAccent))
                    KindBadge(if (node.meta.folder) "folder" else kindForName(node.meta.name + when (node.meta.mime) {
                        "application/vnd.google-apps.document" -> ".docx"
                        "application/vnd.google-apps.spreadsheet" -> ".xlsx"
                        "application/vnd.google-apps.presentation" -> ".pptx"
                        "application/vnd.google-apps.drawing" -> ".pdf"
                        else -> ""
                    }), 32)
                    Spacer(Modifier.width(12.dp))
                    Column(Modifier.weight(1f)) {
                        Text(node.meta.name, style = MaterialTheme.typography.bodyLarge, color = Text1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        val sub = node.meta.googleKind ?: if (!node.meta.folder && node.meta.size >= 0) humanSize(node.meta.size) else null
                        if (sub != null) Text(sub, style = MaterialTheme.typography.bodySmall, color = Text2, maxLines = 1)
                    }
                }
            }
        }
        Column(Modifier.fillMaxWidth().background(Surface1).padding(horizontal = 20.dp, vertical = 12.dp)) {
            Text(
                when {
                    folders == 0 && files == 0 -> "Nothing selected yet"
                    else -> "Selected: " + listOfNotNull(
                        folders.takeIf { it > 0 }?.let { "$it folder${if (it == 1) "" else "s"} with everything in ${if (it == 1) "it" else "them"}" },
                        files.takeIf { it > 0 }?.let { "$it file${if (it == 1) "" else "s"}" },
                    ).joinToString(" and ")
                },
                style = MaterialTheme.typography.bodyMedium, color = Text2,
            )
            Spacer(Modifier.height(10.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                OutlinedButton(onClick = { onSelectAll(root.state != ToggleableState.On) }, modifier = Modifier.height(48.dp)) {
                    Text(if (root.state == ToggleableState.On) "Select none" else "Select all", color = Text1)
                }
                Button(
                    onClick = onImport, enabled = folders + files > 0,
                    colors = ButtonDefaults.buttonColors(containerColor = Accent, contentColor = OnAccent),
                    modifier = Modifier.weight(1f).height(48.dp),
                ) { Text("Import to TDrive") }
            }
        }
    }
}

@Composable
private fun ImportProgress(s: ImportStatus, name: String, speed: Long, onAnswer: (String) -> Unit, onStop: () -> Unit, onDone: () -> Unit) {
    val active = s.phase in activePhases
    Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp).clip(RoundedCornerShape(20.dp)).background(Surface1).padding(20.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            if (active) CircularProgressIndicator(color = Accent, strokeWidth = 2.dp, modifier = Modifier.size(22.dp))
            else Icon(Icons.Filled.CheckCircle, null, tint = if (s.phase == "done" && s.failed.isEmpty()) Success else Danger, modifier = Modifier.size(24.dp))
            Spacer(Modifier.width(12.dp))
            Text(
                when (s.phase) {
                    "scanning" -> "Looking through ${name.ifBlank { "the link" }}..."
                    "asking" -> if (s.existing == 1) "1 file is already in TDrive" else "${s.existing} files are already in TDrive"
                    "moving" -> "Importing ${name.ifBlank { "from ${s.dest}" }}"
                    "done" -> "Finished"
                    "cancelled" -> "Stopped"
                    else -> "Stopped"
                },
                style = MaterialTheme.typography.titleMedium, color = Text1,
            )
        }
        if (s.phase == "asking") {
            Spacer(Modifier.height(12.dp))
            s.existingNames.forEach {
                Text(it, style = MaterialTheme.typography.bodySmall, color = Text2, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            if (s.existing > s.existingNames.size) {
                Text("and ${s.existing - s.existingNames.size} more", style = MaterialTheme.typography.bodySmall, color = Text3)
            }
            Spacer(Modifier.height(16.dp))
            Button(onClick = { onAnswer("replace") }, colors = ButtonDefaults.buttonColors(containerColor = Accent, contentColor = OnAccent),
                modifier = Modifier.fillMaxWidth().height(48.dp)) { Text("Replace") }
            Text("Uses the new version. The old one goes to Trash.", style = MaterialTheme.typography.bodySmall, color = Text3,
                modifier = Modifier.padding(top = 4.dp, bottom = 10.dp))
            OutlinedButton(onClick = { onAnswer("keep") }, modifier = Modifier.fillMaxWidth().height(48.dp)) { Text("Keep both", color = Text1) }
            Spacer(Modifier.height(8.dp))
            OutlinedButton(onClick = { onAnswer("skip") }, modifier = Modifier.fillMaxWidth().height(48.dp)) { Text("Skip", color = Text1) }
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                TextButton(onClick = onStop) { Text("Stop", color = Danger) }
            }
            return@Column
        }
        Spacer(Modifier.height(14.dp))
        val fraction = when {
            s.filesTotal > 0 -> s.filesDone.toFloat() / s.filesTotal
            s.phase == "done" -> 1f
            else -> 0f
        }
        if (s.phase == "scanning") LinearProgressIndicator(color = Accent, trackColor = Surface3, modifier = Modifier.fillMaxWidth().height(4.dp).clip(RoundedCornerShape(2.dp)))
        else LinearProgressIndicator(progress = { fraction }, color = Accent, trackColor = Surface3, modifier = Modifier.fillMaxWidth().height(4.dp).clip(RoundedCornerShape(2.dp)))
        Spacer(Modifier.height(10.dp))
        Text(
            if (s.phase == "scanning") "${s.found} items found"
            else buildString {
                append("${s.filesDone} of ${s.filesTotal} files  ·  ${humanSize(s.bytes)}")
                if (active && speed > 0) append("  ·  ${humanSize(speed)}/s")
                append("  ·  ${(fraction * 100).toInt()}%")
            },
            style = MaterialTheme.typography.bodyMedium, color = Text2,
        )
        if (active && s.current.isNotBlank()) {
            Text(s.current, style = MaterialTheme.typography.bodySmall, color = Text3, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        if (s.skipped > 0) {
            Text("${s.skipped} already in TDrive, skipped", style = MaterialTheme.typography.bodySmall, color = Text2)
        }
        if (s.failed.isNotEmpty()) {
            Spacer(Modifier.height(8.dp))
            Text("${s.failed.size} couldn't be copied (first: ${s.failed.first()})", style = MaterialTheme.typography.bodySmall, color = Danger)
        }
        if (s.error.isNotBlank()) Text(s.error, style = MaterialTheme.typography.bodySmall, color = Danger)
        if (!active && s.phase == "done") {
            Spacer(Modifier.height(8.dp))
            Text("Find it in the TDrive folder \"${s.dest}\". It shows on your computer too.", style = MaterialTheme.typography.bodySmall, color = Text2)
        }
        Spacer(Modifier.height(16.dp))
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
            if (active) TextButton(onClick = onStop) { Text("Stop", color = Danger) }
            else Button(onClick = onDone, colors = ButtonDefaults.buttonColors(containerColor = Accent, contentColor = OnAccent)) { Text("Done") }
        }
        if (active) Text("You can leave this screen; the import keeps going.", style = MaterialTheme.typography.bodySmall, color = Text3)
    }
}

@Composable
fun DriveLinkIcon() = Icon(Icons.Filled.AddLink, null, tint = Accent)
