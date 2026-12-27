package chat.agent.phone

import java.io.File
import java.security.GeneralSecurityException
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.zip.ZipFile
import javax.crypto.Cipher
import javax.crypto.spec.GCMParameterSpec

/**
 * What the phone keeps, so that the app opens at once and fetches nothing twice: the files of the page, which are no secret, and
 * the latest messages, the pictures and what the owner has written. Those lie here sealed with the secret of the code, and go with it.
 */
class Shelf(files: File, private val cache: File, private val secret: () -> ByteArray?) {
    private val pageFile = files.resolve("page.zip")
    private val chatFile = files.resolve("chat")
    private val memoryFile = files.resolve("memory")
    private val unsentFile = files.resolve("unsent")
    private val pictures = cache.resolve("seen")
    /** Pictures that went to another app of the phone, which reads them here. */
    private val shared = cache.resolve("pictures")
    private var page: ZipFile? = null

    val hasPage get() = pageFile.exists()
    val hasChat get() = hasPage && chatFile.exists()

    /** By this the Mac knows whether it has another page; empty if there is none here. */
    val version get() = if (hasPage) MessageDigest.getInstance("SHA-256").digest(pageFile.readBytes()).joinToString("") { "%02x".format(it) } else ""

    /** What the page may do, as the Mac says it, and one of its files. */
    @Synchronized
    fun file(name: String): Pair<String, ByteArray>? = try {
        val page = page ?: ZipFile(pageFile).also { page = it }
        page.getEntry(name)?.let { page.comment.orEmpty() to page.getInputStream(it).readBytes() }
    } catch (e: java.io.IOException) {
        pageFile.delete() // it comes again
        null
    }

    @Synchronized
    fun keepPage(zip: ByteArray) {
        page?.close()
        page = null
        keep(pageFile, zip)
    }

    /** The latest messages, as the page had them when it was closed. */
    var chat: String?
        get() = open(chatFile)?.decodeToString()
        set(text) = write(chatFile, text)

    /** What the page remembers by itself, such as what is half written. */
    var memory: String?
        get() = open(memoryFile)?.decodeToString()
        set(text) = write(memoryFile, text)

    /** What the owner has written and the Mac does not have yet (Outbox). */
    var unsent: String?
        get() = open(unsentFile)?.decodeToString()
        set(text) = write(unsentFile, text)

    /** A picture never changes: its name comes from what is in it. */
    fun picture(name: String): ByteArray? = open(pictures.resolve(name))?.also { pictures.resolve(name).setLastModified(System.currentTimeMillis()) }

    fun keepPicture(name: String, body: ByteArray) {
        pictures.mkdirs()
        seal(pictures.resolve(name), body)
    }

    fun share(name: String, body: ByteArray): File {
        shared.mkdirs()
        return shared.resolve(name).apply { writeBytes(body) }
    }

    /** The app of another version, until it takes the place of this one. */
    fun app(version: Long) = cache.resolve("$version.apk")

    /** The pictures that were not looked at for the longest time make room. */
    fun tidy() {
        cache.listFiles()?.filter { it.extension == "apk" && System.currentTimeMillis() - it.lastModified() > DAY }?.forEach { it.delete() }
        shared.listFiles()?.filter { System.currentTimeMillis() - it.lastModified() > DAY }?.forEach { it.delete() }
        var room = ROOM
        pictures.listFiles()?.sortedByDescending { it.lastModified() }?.forEach {
            room -= it.length()
            if (room < 0) it.delete()
        }
    }

    fun clear() {
        chatFile.delete()
        memoryFile.delete()
        unsentFile.delete()
        pictures.deleteRecursively()
        shared.deleteRecursively()
    }

    private fun write(file: File, text: String?) { if (text.isNullOrEmpty()) file.delete() else seal(file, text.toByteArray()) }

    private fun seal(file: File, body: ByteArray) {
        val nonce = ByteArray(12).also { SecureRandom().nextBytes(it) }
        keep(file, nonce + (cipher(Cipher.ENCRYPT_MODE, nonce) ?: return).doFinal(body))
    }

    private fun open(file: File): ByteArray? = try {
        val all = file.readBytes()
        cipher(Cipher.DECRYPT_MODE, all.copyOf(12))?.doFinal(all, 12, all.size - 12)
    } catch (e: java.io.IOException) { null } catch (e: GeneralSecurityException) { null } catch (e: IllegalArgumentException) { null }

    private fun cipher(mode: Int, nonce: ByteArray) = secret()?.let { secret ->
        Cipher.getInstance("AES/GCM/NoPadding").apply { init(mode, Sealed.key(secret, "kept".toByteArray(), "agent-chat kept"), GCMParameterSpec(128, nonce)) }
    }

    /** Whole or not at all: the phone may be switched off meanwhile. */
    fun keep(file: File, body: ByteArray) {
        val fresh = file.resolveSibling(file.name + ".new")
        fresh.writeBytes(body)
        fresh.renameTo(file)
    }

    private companion object {
        const val DAY = 86_400_000L
        const val ROOM = 100_000_000L
    }
}
