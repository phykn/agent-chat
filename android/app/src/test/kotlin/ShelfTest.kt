package chat.agent.phone

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.ByteArrayOutputStream
import java.io.RandomAccessFile
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream

class ShelfTest {
    @get:Rule val folder = TemporaryFolder()
    private var secret: ByteArray? = ByteArray(32) { it.toByte() }
    private lateinit var shelf: Shelf

    @Before
    fun start() { shelf = Shelf(folder.newFolder("files"), folder.newFolder("cache")) { secret } }

    private fun all() = folder.root.walk().filter { it.isFile }.toList()
    private fun page(text: String) = ByteArrayOutputStream().also { out ->
        ZipOutputStream(out).use {
            it.setComment("default-src 'self'")
            it.putNextEntry(ZipEntry("index.html"))
            it.write(text.toByteArray())
        }
    }.toByteArray()

    @Test
    fun theChatAndItsPicturesLieSealed() {
        shelf.chat = "our secret plan"
        shelf.unsent = "a secret answer"
        shelf.memory = "half a secret"
        shelf.keepPicture("a.webp", "a secret face".toByteArray())
        assertEquals("our secret plan", shelf.chat)
        assertEquals("a secret answer", shelf.unsent)
        assertEquals("half a secret", shelf.memory)
        assertEquals("a secret face", shelf.picture("a.webp")!!.decodeToString())
        assertEquals(4, all().size)
        for (file in all()) assertFalse("secret" in file.readBytes().decodeToString())
        // Another code cannot open them, and none has nothing to open.
        secret = ByteArray(32)
        assertNull(shelf.chat)
        assertNull(shelf.picture("a.webp"))
        secret = null
        assertNull(shelf.chat)
        shelf.chat = "too late"
        secret = ByteArray(32) { it.toByte() }
        assertEquals("our secret plan", shelf.chat)
        // What went out leaves nothing behind.
        shelf.unsent = null
        assertNull(shelf.unsent)
        assertEquals(3, all().size)
    }

    @Test
    fun whatWasTamperedWithOrCutOffIsNotShown() {
        shelf.chat = "hello"
        val file = all().single()
        val whole = file.readBytes()
        file.writeBytes(whole.copyOf(whole.size - 1))
        assertNull(shelf.chat)
        file.writeBytes(ByteArray(3))
        assertNull(shelf.chat)
        file.writeBytes(whole)
        assertEquals("hello", shelf.chat)
        // The phone went off in the middle of writing.
        file.resolveSibling("chat.new").writeBytes(whole.copyOf(5))
        assertEquals("hello", shelf.chat)
        shelf.chat = "hello again"
        assertEquals("hello again", shelf.chat)
        assertEquals(1, all().size)
    }

    @Test
    fun nothingOfTheChatStaysOnAPhoneThatIsCutOff() {
        shelf.keepPage(page("the page"))
        shelf.chat = "hello"
        shelf.unsent = "an answer"
        shelf.memory = "half an answer"
        shelf.keepPicture("a.webp", ByteArray(9))
        shelf.share("b.png", ByteArray(9))
        assertTrue(shelf.hasChat)
        shelf.clear()
        assertFalse(shelf.hasChat)
        assertEquals(listOf("page.zip"), all().map { it.name })
        // The page has nothing of the chat, and saves the way when a new code is scanned.
        assertTrue(shelf.hasPage)
    }

    @Test
    fun servesThePageThatCameLast() {
        assertEquals("", shelf.version)
        assertNull(shelf.file("index.html"))
        shelf.keepPage(page("one"))
        val first = shelf.version
        assertEquals("default-src 'self'" to "one", shelf.file("index.html")!!.let { (policy, body) -> policy to body.decodeToString() })
        assertNull(shelf.file("other.js"))
        shelf.keepPage(page("two"))
        assertEquals("two", shelf.file("index.html")!!.second.decodeToString())
        assertFalse(first == shelf.version || first.length != 64)
        // One that is broken goes, so that it comes again.
        shelf.keepPage("no zip".toByteArray())
        assertNull(shelf.file("index.html"))
        assertFalse(shelf.hasPage)
    }

    @Test
    fun picturesNotSeenForLongMakeRoom() {
        for ((i, name) in listOf("old", "seen", "new").withIndex()) {
            shelf.keepPicture(name, ByteArray(1))
            val file = all().single { it.name == name }
            RandomAccessFile(file, "rw").use { it.setLength(60_000_000L / (i + 1)) }
            file.setLastModified(1_000_000L * (i + 1))
        }
        // 60, 30 and 20 MB: the one that nobody has seen for the longest time is too much.
        shelf.share("sent.png", ByteArray(9)).setLastModified(1)
        shelf.share("just sent.png", ByteArray(9))
        shelf.tidy()
        assertEquals(setOf("seen", "new", "just sent.png"), all().map { it.name }.toSet())
    }

    @Test
    fun aPictureThatIsLookedAtStays() {
        shelf.keepPicture("a.webp", byteArrayOf(1, 2, 3))
        all().single().setLastModified(1)
        assertArrayEquals(byteArrayOf(1, 2, 3), shelf.picture("a.webp"))
        assertTrue(all().single().lastModified() > 1_000_000)
    }
}
