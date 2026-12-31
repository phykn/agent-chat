package chat.agent.phone

import android.Manifest
import android.content.pm.PackageManager
import androidx.activity.ComponentActivity
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.content.ContextCompat
import org.json.JSONObject

/** Begins and ends to listen (Listening) as the page wants it, and asks for the owner's yes before the first time. Made with the
 * window, as Android wants that of whoever asks. */
class Microphone(private val window: ComponentActivity, loud: (Int, Float) -> Unit, tell: (Int, String, String) -> Unit) {
    private val listening by lazy { Listening(window, loud, tell) }
    private var wanted: Pair<Int, String>? = null // what the page wants to hear once Android has allowed it
    private val allow = window.registerForActivityResult(ActivityResultContracts.RequestPermission()) { isAllowed ->
        val (id, language) = wanted ?: return@registerForActivityResult
        wanted = null
        if (isAllowed) listening.start(id, language) else listening.refuse(id, "denied")
    }

    /** what: a number and a language, or nothing to stop. */
    fun listen(what: JSONObject?) {
        wanted = null
        if (what == null) return listening.stop()
        val id = what.getInt("id")
        val language = what.getString("language")
        if (ContextCompat.checkSelfPermission(window, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) return listening.start(id, language)
        wanted = id to language
        allow.launch(Manifest.permission.RECORD_AUDIO)
    }

    fun end() = listening.end()
}
