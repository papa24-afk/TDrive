package app.tdrive

import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.OpenableColumns
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Lock
import androidx.compose.material3.MaterialTheme
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.material.icons.filled.Visibility
import androidx.compose.material.icons.filled.VisibilityOff
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.launch

class MainActivity : ComponentActivity() {
    private var incomingUris by mutableStateOf<List<Uri>>(emptyList())

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        extractIncoming(intent)
        setContent {
            TDriveTheme {
                Surface(Modifier.fillMaxSize(), color = Bg) {
                    AppRoot(incomingUris = incomingUris, onConsumedIncoming = { incomingUris = emptyList() })
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        extractIncoming(intent)
    }

    private fun extractIncoming(intent: Intent?) {
        if (intent == null) return
        val uris = when (intent.action) {
            Intent.ACTION_SEND -> {
                val u = if (Build.VERSION.SDK_INT >= 33) intent.getParcelableExtra(Intent.EXTRA_STREAM, Uri::class.java)
                else @Suppress("DEPRECATION") intent.getParcelableExtra(Intent.EXTRA_STREAM)
                listOfNotNull(u)
            }
            Intent.ACTION_SEND_MULTIPLE -> {
                val list = if (Build.VERSION.SDK_INT >= 33) intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM, Uri::class.java)
                else @Suppress("DEPRECATION") intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM)
                list ?: emptyList()
            }
            else -> emptyList()
        }
        if (uris.isNotEmpty()) incomingUris = uris
    }
}

@Composable
fun AppRoot(incomingUris: List<Uri> = emptyList(), onConsumedIncoming: () -> Unit = {}) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var stage by remember { mutableStateOf("loading") }
    var error by remember { mutableStateOf<String?>(null) }

    fun recheck() {
        scope.launch {
            stage = "loading"
            stage = try {
                Bridge.status()
            } catch (e: Exception) {
                error = e.message
                "offline"
            }
        }
    }

    LaunchedEffect(Unit) {
        stage = try {
            Bridge.init(context)
            Bridge.status()
        } catch (e: Exception) {
            error = e.message
            "offline"
        }
    }

    LaunchedEffect(stage) {
        if (stage == "need_unlock_existing") {
            val saved = SecretStore.load(context) ?: return@LaunchedEffect
            stage = "loading"
            stage = try {
                Bridge.unlock(saved)
                "ready"
            } catch (e: Exception) {
                if (e.message.orEmpty().contains("password", true)) SecretStore.clear(context)
                "need_unlock_existing_manual"
            }
        }
    }

    Box(Modifier.fillMaxSize().systemBarsPadding()) {
        when (stage) {
            "loading" -> Loading()
            "offline" -> Form(
                title = "Can't reach Telegram",
                subtitle = error ?: "Check your internet connection and try again.",
                button = "Try again",
                onSubmit = { recheck() },
            )
            "need_api" -> ApiForm(onDone = { recheck() })
            "need_login" -> LoginForm(onDone = { recheck() })
            "need_unlock_new", "need_unlock_existing", "need_unlock_existing_manual" ->
                if (stage == "need_unlock_existing" && SecretStore.load(context) != null) Loading()
                else UnlockForm(fresh = stage == "need_unlock_new", onDone = { password ->
                    SecretStore.save(context, password)
                    stage = "ready"
                })
            else -> HomeScreen(
                incomingUris = incomingUris,
                onConsumedIncoming = onConsumedIncoming,
                onSignedOut = { recheck() },
            )
        }
    }
}

@Composable
fun Loading() {
    Box(Modifier.fillMaxSize().background(Bg), contentAlignment = Alignment.Center) {
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            Image(painterResource(R.drawable.logo), contentDescription = null, modifier = Modifier.size(72.dp))
            Spacer(Modifier.height(32.dp))
            CircularProgressIndicator(color = Accent, strokeWidth = 3.dp, modifier = Modifier.size(28.dp))
        }
    }
}

@Composable
fun Form(
    title: String,
    subtitle: String,
    button: String,
    busy: Boolean = false,
    error: String? = null,
    onSubmit: () -> Unit,
    secondary: Pair<String, () -> Unit>? = null,
    step: Int = 0,
    steps: Int = 0,
    fields: @Composable () -> Unit = {},
) {
    Column(
        Modifier.fillMaxSize().background(Bg).imePadding().verticalScroll(rememberScrollState()).padding(horizontal = 24.dp),
    ) {
        Spacer(Modifier.height(56.dp))
        Image(painterResource(R.drawable.logo), contentDescription = null, modifier = Modifier.size(48.dp))
        Spacer(Modifier.height(24.dp))
        if (steps > 1) {
            Text("Step ${step + 1} of $steps", style = MaterialTheme.typography.labelLarge, color = Accent)
            Spacer(Modifier.height(8.dp))
        }
        Text(title, style = MaterialTheme.typography.headlineMedium, color = Text1)
        Spacer(Modifier.height(12.dp))
        Text(subtitle, style = MaterialTheme.typography.bodyLarge, color = Text2)
        Spacer(Modifier.height(32.dp))
        fields()
        if (error != null) {
            Spacer(Modifier.height(4.dp))
            Text(error, style = MaterialTheme.typography.bodyMedium, color = Danger)
        }
        Spacer(Modifier.height(24.dp))
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            if (secondary != null) {
                TextButton(onClick = secondary.second, enabled = !busy) { Text(secondary.first, style = MaterialTheme.typography.labelLarge) }
            }
            Spacer(Modifier.weight(1f))
            Button(
                onClick = onSubmit,
                enabled = !busy,
                colors = ButtonDefaults.buttonColors(containerColor = Accent, contentColor = OnAccent, disabledContainerColor = Surface3),
                contentPadding = PaddingValues(horizontal = 24.dp),
                modifier = Modifier.height(40.dp),
            ) {
                if (busy) CircularProgressIndicator(color = Text2, strokeWidth = 2.dp, modifier = Modifier.size(18.dp))
                else Text(button, style = MaterialTheme.typography.labelLarge)
            }
        }
        Spacer(Modifier.height(48.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Outlined.Lock, null, tint = Text3, modifier = Modifier.size(16.dp))
            Spacer(Modifier.width(8.dp))
            Text("Files are encrypted on your device before upload", style = MaterialTheme.typography.bodySmall, color = Text3)
        }
        Spacer(Modifier.height(24.dp))
    }
}

@Composable
fun Field(value: String, onChange: (String) -> Unit, label: String, password: Boolean = false, type: KeyboardType = KeyboardType.Text) {
    var visible by remember { mutableStateOf(false) }
    OutlinedTextField(
        value = value,
        onValueChange = onChange,
        label = { Text(label) },
        singleLine = true,
        visualTransformation = if (password && !visible) PasswordVisualTransformation() else androidx.compose.ui.text.input.VisualTransformation.None,
        keyboardOptions = KeyboardOptions(keyboardType = if (password) KeyboardType.Password else type),
        trailingIcon = if (password) {
            {
                IconButton(onClick = { visible = !visible }) {
                    Icon(if (visible) Icons.Filled.VisibilityOff else Icons.Filled.Visibility,
                        if (visible) "Hide password" else "Show password", tint = Text2)
                }
            }
        } else null,
        shape = RoundedCornerShape(4.dp),
        colors = OutlinedTextFieldDefaults.colors(
            focusedBorderColor = Accent, unfocusedBorderColor = Text3,
            focusedLabelColor = Accent, unfocusedLabelColor = Text2,
            focusedContainerColor = Color.Transparent, unfocusedContainerColor = Color.Transparent, cursorColor = Accent,
        ),
        modifier = Modifier.fillMaxWidth().padding(vertical = 6.dp),
    )
}
@Composable
fun ApiForm(onDone: () -> Unit) {
    val links = androidx.compose.ui.platform.LocalUriHandler.current
    val scope = rememberCoroutineScope()
    var id by remember { mutableStateOf("") }
    var hash by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    Form(
        title = "Your Telegram API key",
        subtitle = "TDrive uses your own free Telegram API key. Sign in at my.telegram.org/apps, create an app with any name, then copy its App api_id and App api_hash here. They stay on this phone.",
        button = "Continue", busy = busy, error = error,
        onSubmit = {
            scope.launch {
                busy = true
                error = null
                try {
                    Bridge.setApi(id.trim(), hash.trim())
                    onDone()
                } catch (e: Exception) {
                    error = e.message
                }
                busy = false
            }
        },
        secondary = "Open my.telegram.org" to { links.openUri("https://my.telegram.org/apps") },
    ) {
        Field(id, { id = it }, "API ID", type = KeyboardType.Number)
        Field(hash, { hash = it }, "API hash")
    }
}

@Composable
fun LoginForm(onDone: () -> Unit) {
    val scope = rememberCoroutineScope()
    var step by remember { mutableStateOf("phone") }
    var phone by remember { mutableStateOf("") }
    var code by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }

    fun run(block: suspend () -> Unit) {
        scope.launch {
            busy = true
            error = null
            try {
                block()
            } catch (e: Exception) {
                error = e.message
            }
            busy = false
        }
    }

    when (step) {
        "phone" -> Form(
            title = "Sign in with Telegram",
            subtitle = "Your files live in your own Telegram, encrypted before they leave your devices.",
            button = "Send code", busy = busy, error = error, step = 0, steps = 3,
            onSubmit = { run { Bridge.sendCode(phone); step = "code" } },
        ) { Field(phone, { phone = it }, "Phone number (+1 555 000 0000)", type = KeyboardType.Phone) }
        "code" -> Form(
            title = "Enter the code",
            subtitle = "Telegram sent a login code to your Telegram app.",
            button = "Sign in", busy = busy, error = error, step = 1, steps = 3,
            onSubmit = { run { if (Bridge.signInCode(code) == "ok") onDone() else step = "password" } },
            secondary = "Use a different number" to { step = "phone"; code = "" },
        ) { Field(code, { code = it }, "Login code", type = KeyboardType.Number) }
        else -> Form(
            title = "Two-step verification",
            subtitle = "Enter your Telegram cloud password.",
            button = "Sign in", busy = busy, error = error, step = 2, steps = 3,
            onSubmit = { run { Bridge.signInPassword(password); onDone() } },
        ) { Field(password, { password = it }, "Cloud password", password = true) }
    }
}

@Composable
fun UnlockForm(fresh: Boolean, onDone: (String) -> Unit) {
    val scope = rememberCoroutineScope()
    var password by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    var noBackup by remember { mutableStateOf(false) }

    fun submit(createNew: Boolean = false) {
        if (password.isBlank()) {
            error = "Enter a TDrive password"
            return
        }
        scope.launch {
            busy = true
            error = null
            try {
                if (createNew) Bridge.createFresh(password) else Bridge.unlock(password)
                onDone(password)
            } catch (e: Exception) {
                val msg = e.message ?: "Could not unlock"
                if (msg.contains("No index backup", true)) {
                    noBackup = true
                    error = "No TDrive backup was found in your Saved Messages. Open TDrive on your PC, or tap \"Create new drive\" below to start fresh."
                } else {
                    error = msg
                }
            }
            busy = false
        }
    }

    Form(
        title = if (fresh) "Connect your TDrive" else "Unlock your drive",
        subtitle = if (fresh) "Enter the TDrive encryption password you use on your computer. Your file list is restored from the encrypted backup in your Saved Messages."
        else "Enter your TDrive encryption password.",
        button = if (fresh) "Restore my files" else "Unlock",
        busy = busy, error = error,
        onSubmit = { submit(createNew = false) },
        secondary = if (fresh || noBackup) "Create new drive instead" to { if (!busy) submit(createNew = true) } else null,
    ) { Field(password, { password = it }, "TDrive password", password = true) }
}
