package chat.agent.phone

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Test
import java.security.GeneralSecurityException

/** The values come from phone.py (tests/test_phone.py checks the same ones there). */
class SealedTest {
    private val secret = ByteArray(32) { it.toByte() }
    private val phoneSalt = ByteArray(16) { 1 }
    private val macSalt = ByteArray(16) { 2 }
    private fun bytes(hex: String) = hex.chunked(2).map { it.toInt(16).toByte() }.toByteArray()

    @Test
    fun speaksAsTheMacDoes() {
        val talk = Sealed(secret, phoneSalt, macSalt)
        assertArrayEquals(bytes(FROM_PHONE), talk.seal("""{"id": 1}""", "hi".toByteArray()))
        val (head, body) = talk.open(bytes(FROM_MAC))
        assertEquals("""{"id": 1}""", head)
        assertEquals("yes", String(body))
        assertThrows(GeneralSecurityException::class.java) { talk.open(bytes(FROM_MAC)) }
    }

    @Test
    fun knowsACode() {
        val key = "k".repeat(43)
        val secret = "A".repeat(43)
        assertEquals("agent-chat-1a.me.workers.dev", Code.from("agentchat:1:agent-chat-1a.me.workers.dev:$key:$secret\n")?.host)
        for (bad in listOf("", "https://github.com", "agentchat:1:evil.example:$key:$secret", "agentchat:2:a.workers.dev:$key:$secret")) assertNull(Code.from(bad))
    }

    private companion object {
        const val FROM_PHONE = "031a2a70df9175ff7219fd3281e0e2684b2b346c8340be0ca259a545025a468e"
        const val FROM_MAC = "03885f8a053aa85fa4c3dcd590bbc1a7442ab11ab2fcc6c1f41823fed6c7514575"
    }
}
