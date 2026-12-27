package chat.agent.phone

import android.annotation.SuppressLint
import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyPermanentlyInvalidatedException
import android.security.keystore.KeyProperties
import android.security.keystore.UserNotAuthenticatedException
import android.util.Base64
import java.security.GeneralSecurityException
import java.security.InvalidKeyException
import java.security.KeyStore
import java.security.ProviderException
import javax.crypto.BadPaddingException
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** What the QR code of the Mac says: where to meet, the key for that place, and the secret that only the two know. */
class Code private constructor(val host: String, val key: String, val secret: ByteArray) {
    companion object {
        private val FORM = Regex("""agentchat:1:([a-z0-9.-]+\.workers\.dev):([\w-]{20,}):([\w-]{43})""")

        fun from(text: String): Code? = FORM.matchEntire(text.trim())?.destructured?.let { (host, key, secret) ->
            Code(host, key, java.util.Base64.getUrlDecoder().decode(secret))
        }
    }
}

/** What this phone keeps. The code is encrypted with a key that never leaves the phone's own key store. */
class Kept(context: Context) {
    companion object {
        /** So many seconds the owner may be away before the lock asks again. */
        const val AWAY = 60
    }

    private val prefs = context.getSharedPreferences("kept", Context.MODE_PRIVATE)

    @Volatile private var read: Code? = null
    val hasCode get() = prefs.contains("code")
    /** The key store takes its time, so it is asked once. */
    val code: Code? get() = read ?: synchronized(this) { read ?: decrypt()?.let(Code::from).also { read = it } }

    private fun decrypt() = try {
        prefs.getString("code", null)?.let { Base64.decode(it, Base64.NO_WRAP) }?.let {
            String(cipher(Cipher.DECRYPT_MODE, it.copyOf(12)).doFinal(it, 12, it.size - 12))
        }
    } catch (e: GeneralSecurityException) {
        // The key store was emptied, so the code has to be scanned again. Any other trouble there may pass.
        if (e is BadPaddingException || e is InvalidKeyException) prefs.edit().remove("code").apply()
        null
    } catch (e: ProviderException) { null }

    /** Another code, or none. What the owner has set for this phone stays. */
    @Synchronized
    fun take(text: String?) = prefs.edit().run {
        read = text?.let(Code::from)
        remove("told")
        if (text == null) remove("code") else cipher(Cipher.ENCRYPT_MODE, null).let {
            putString("code", Base64.encodeToString(it.iv + it.doFinal(text.toByteArray()), Base64.NO_WRAP))
        }
        apply()
    }

    var notify by Switch("notify", true)
    var lock by Switch("lock", true)

    /** Whether the owner has begun an update, and looks for the app when it is there again (Updates). Written at once: the update
     * ends this app. */
    var reopen: Boolean
        get() = prefs.getBoolean("reopen", false)
        @SuppressLint("ApplySharedPref")
        set(on) { prefs.edit().putBoolean("reopen", on).commit() }
    /** Versions of this app: the one that the Mac has, the one that the owner was asked about, and one that did not come by itself. */
    var newest by Version("newest")
    var offered by Version("offered")
    var stuck by Version("stuck")

    /** The last message that the owner was told of; -1 before the first look into the chat. */
    var told: Long
        get() = prefs.getLong("told", -1)
        set(id) = prefs.edit().putLong("told", id).apply()

    private inner class Version(val name: String) {
        operator fun getValue(kept: Kept, property: Any?) = prefs.getLong(name, 0)
        operator fun setValue(kept: Kept, property: Any?, version: Long) = prefs.edit().putLong(name, version).apply()
    }

    private inner class Switch(val name: String, val first: Boolean) {
        operator fun getValue(kept: Kept, property: Any?) = prefs.getBoolean(name, first)
        operator fun setValue(kept: Kept, property: Any?, on: Boolean) = prefs.edit().putBoolean(name, on).apply()
    }

    /** Whether the owner has just shown that it is them, as by unlocking the phone: Android lets this key be used only for a minute
     * after that. */
    fun isOwnerHere(): Boolean = try {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        val key = store.getKey("owner", null) as SecretKey? ?: KeyGenerator.getInstance("AES", "AndroidKeyStore").run {
            @Suppress("DEPRECATION") // its successor came with Android 11
            init(KeyGenParameterSpec.Builder("owner", KeyProperties.PURPOSE_ENCRYPT).setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).setUserAuthenticationRequired(true).setUserAuthenticationValidityDurationSeconds(AWAY).build())
            generateKey()
        }
        try {
            Cipher.getInstance("AES/GCM/NoPadding").init(Cipher.ENCRYPT_MODE, key)
            true
        } catch (e: UserNotAuthenticatedException) {
            false
        } catch (e: KeyPermanentlyInvalidatedException) {
            // The owner has another screen lock now, and the next look makes a key for that one.
            store.deleteEntry("owner")
            false
        }
    } catch (e: GeneralSecurityException) { false } catch (e: ProviderException) { false }

    private fun cipher(mode: Int, iv: ByteArray?) = Cipher.getInstance("AES/GCM/NoPadding").apply {
        if (iv == null) init(mode, storeKey()) else init(mode, storeKey(), GCMParameterSpec(128, iv))
    }

    private fun storeKey(): SecretKey {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        return store.getKey("code", null) as SecretKey? ?: KeyGenerator.getInstance("AES", "AndroidKeyStore").run {
            init(KeyGenParameterSpec.Builder("code", KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build())
            generateKey()
        }
    }
}
