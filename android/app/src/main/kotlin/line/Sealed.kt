package chat.agent.phone

import java.nio.ByteBuffer
import javax.crypto.Cipher
import javax.crypto.Mac
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec

const val HELLO: Byte = 1
const val READY: Byte = 2
const val DATA: Byte = 3

/** One conversation with the Mac, sealed with the secret of the QR code: the other half of Sealed in phone.py. */
class Sealed(secret: ByteArray, phoneSalt: ByteArray, macSalt: ByteArray) {
    private val out = key(secret, phoneSalt + macSalt, "agent-chat phone")
    private val into = key(secret, phoneSalt + macSalt, "agent-chat mac")
    private var sent = 0L
    private var got = 0L

    fun seal(head: String, body: ByteArray): ByteArray {
        val plain = head.toByteArray()
        val all = ByteBuffer.allocate(4 + plain.size + body.size).putInt(plain.size).put(plain).put(body).array()
        return byteArrayOf(DATA) + run(Cipher.ENCRYPT_MODE, out, ++sent, all, 0)
    }

    /** The head and the body; throws if anybody has touched it. */
    fun open(message: ByteArray): Pair<String, ByteArray> {
        val plain = ByteBuffer.wrap(run(Cipher.DECRYPT_MODE, into, got + 1, message, 1))
        got++
        val head = ByteArray(plain.getInt()).also { plain.get(it) }
        return String(head) to ByteArray(plain.remaining()).also { plain.get(it) }
    }

    private fun run(mode: Int, key: SecretKeySpec, count: Long, data: ByteArray, from: Int): ByteArray {
        val nonce = ByteBuffer.allocate(12).putInt(0).putLong(count).array()
        return Cipher.getInstance("AES/GCM/NoPadding").run {
            init(mode, key, GCMParameterSpec(128, nonce))
            doFinal(data, from, data.size - from)
        }
    }

    companion object {
        /** HKDF with SHA-256, one block long. */
        fun key(secret: ByteArray, salt: ByteArray, info: String) =
            SecretKeySpec(hmac(hmac(salt, secret), info.toByteArray() + 1), "AES")

        private fun hmac(key: ByteArray, data: ByteArray): ByteArray =
            Mac.getInstance("HmacSHA256").run { init(SecretKeySpec(key, "HmacSHA256")); doFinal(data) }
    }
}
