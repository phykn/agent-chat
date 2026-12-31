package chat.agent.phone

import android.view.WindowManager
import androidx.biometric.BiometricManager
import androidx.biometric.BiometricManager.Authenticators.BIOMETRIC_WEAK
import androidx.biometric.BiometricManager.Authenticators.DEVICE_CREDENTIAL
import androidx.biometric.BiometricPrompt
import androidx.core.content.ContextCompat
import androidx.fragment.app.FragmentActivity

/** Keeps the chat out of sight until the owner has shown that it is them, by finger, face or the code of the phone. onOpen: they
 * just did. */
class Lock(private val window: FragmentActivity, private val onOpen: () -> Unit) {
    private val app get() = window.application as App
    var isAsking = false
        private set

    val canLock get() = BiometricManager.from(window).canAuthenticate(BIOMETRIC_WEAK or DEVICE_CREDENTIAL) == BiometricManager.BIOMETRIC_SUCCESS
    val isOn get() = !app.isUnlocked && app.kept.lock && canLock

    /** Whoever has just unlocked the phone need not unlock the chat as well. Returns whether this opened it. */
    fun letIn(): Boolean {
        if (!isOn || !app.kept.isOwnerHere()) return false
        app.isUnlocked = true
        return true
    }

    fun open() {
        isAsking = true
        val asked = BiometricPrompt(window, ContextCompat.getMainExecutor(window), object : BiometricPrompt.AuthenticationCallback() {
            override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                isAsking = false
                app.isUnlocked = true
                onOpen()
            }

            override fun onAuthenticationError(code: Int, why: CharSequence) { isAsking = false }
        })
        asked.authenticate(BiometricPrompt.PromptInfo.Builder().setTitle("Agent Chat").setAllowedAuthenticators(BIOMETRIC_WEAK or DEVICE_CREDENTIAL).build())
    }

    /** With the lock on, neither the list of recent apps nor a screenshot shows the chat. */
    fun guard() {
        val on = app.kept.lock && app.kept.hasCode && canLock
        window.window.setFlags(if (on) WindowManager.LayoutParams.FLAG_SECURE else 0, WindowManager.LayoutParams.FLAG_SECURE)
    }
}
