package app.tdrive

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch

const val RELAY_GUIDE = "https://github.com/papa24-afk/TDrive#cloudflare-relay"

data class RelayInfo(val address: String = "", val key: String = "", val proxy: String = "")

suspend fun Bridge.relaySettings(): RelayInfo =
    callJson("relay_settings").let { RelayInfo(it.optString("address"), it.optString("key"), it.optString("proxy")) }

suspend fun Bridge.setRelay(info: RelayInfo) { callText("set_relay", info.address, info.key, info.proxy) }

@Composable
fun RelaySetupScreen(onBack: () -> Unit, toast: (String) -> Unit) {
    val scope = rememberCoroutineScope()
    var info by remember { mutableStateOf(RelayInfo()) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(Unit) { try { info = Bridge.relaySettings() } catch (e: Exception) { error = e.message } }
    RelaySetupContent(info, { info = it }, busy, error, onBack) {
        scope.launch {
            busy = true
            error = null
            try {
                Bridge.setRelay(info)
                toast(if (info.address.isBlank()) "Sharing is off" else "Sharing is ready")
                onBack()
            } catch (e: Exception) {
                error = e.message ?: "Could not save"
            }
            busy = false
        }
    }
}

@Composable
fun RelaySetupContent(info: RelayInfo, onChange: (RelayInfo) -> Unit, busy: Boolean, error: String?, onBack: () -> Unit, onSave: () -> Unit) {
    val links = LocalUriHandler.current
    Column(Modifier.fillMaxSize().background(Bg).imePadding()) {
        SubpageTopBar("Sharing setup", onBack)
        Column(Modifier.verticalScroll(rememberScrollState()).padding(horizontal = 24.dp)) {
            Text("Shared links go through your own free Cloudflare relay. Set it up once, then enter its address and the key you chose. Everything else works without it.",
                style = MaterialTheme.typography.bodyLarge, color = Text2)
            TextButton(onClick = { links.openUri(RELAY_GUIDE) }) { Text("How to set up your relay") }
            Spacer(Modifier.height(8.dp))
            Field(info.address, { onChange(info.copy(address = it)) }, "Relay address (https://...)", type = KeyboardType.Uri)
            Field(info.key, { onChange(info.copy(key = it)) }, "Relay key", password = true)
            Field(info.proxy, { onChange(info.copy(proxy = it)) }, "Proxy (optional)", password = true)
            if (error != null) Text(error, style = MaterialTheme.typography.bodyMedium, color = Danger)
            Spacer(Modifier.height(16.dp))
            Button(onClick = onSave, enabled = !busy, colors = ButtonDefaults.buttonColors(containerColor = Accent, contentColor = OnAccent),
                modifier = Modifier.fillMaxWidth().height(48.dp)) { Text(if (busy) "Checking..." else "Check and save") }
            Spacer(Modifier.height(24.dp))
        }
    }
}