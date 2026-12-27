package chat.agent.phone

import android.app.Activity
import android.content.ClipData
import android.content.ContentValues
import android.content.Intent
import android.net.Uri
import android.os.Environment
import android.provider.MediaStore.Images.Media
import android.widget.Toast
import androidx.core.content.FileProvider
import java.io.IOException

/** Takes pictures out of the chat: into the gallery of the phone, or to another app. */
class Gallery(private val window: Activity, private val app: App) {
    /** The picture goes under the name that it has in the chat. */
    fun takeOut(name: String, type: String, called: String, saves: Boolean, within: Long) {
        if (!Regex("[\\w.-]+").matches(name) || name.startsWith(".")) return
        val file = "${Words.fileName(called)}.${name.substringAfterLast('.')}"
        app.picture(name, within) { body ->
            window.runOnUiThread {
                try {
                    body ?: throw IOException()
                    if (saves) {
                        save(file, type, body)
                        Toast.makeText(window, R.string.saved, Toast.LENGTH_SHORT).show()
                    } else share(type, FileProvider.getUriForFile(window, "chat.agent.phone.pictures", app.shelf.share(file, body)))
                } catch (e: IOException) { Toast.makeText(window, R.string.no_picture, Toast.LENGTH_LONG).show() }
            }
        }
    }

    private fun share(type: String, uri: Uri) {
        val send = Intent(Intent.ACTION_SEND).setType(type).putExtra(Intent.EXTRA_STREAM, uri).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        send.clipData = ClipData.newRawUri(null, uri)
        window.startActivity(Intent.createChooser(send, null))
    }

    private fun save(file: String, type: String, body: ByteArray) {
        val row = ContentValues().apply {
            put(Media.DISPLAY_NAME, file)
            put(Media.MIME_TYPE, type)
            put(Media.RELATIVE_PATH, Environment.DIRECTORY_PICTURES + "/Agent Chat")
            put(Media.IS_PENDING, 1)
        }
        val files = window.contentResolver
        val at = files.insert(Media.EXTERNAL_CONTENT_URI, row) ?: throw IOException()
        try {
            files.openOutputStream(at).use { (it ?: throw IOException()).write(body) }
            files.update(at, ContentValues().apply { put(Media.IS_PENDING, 0) }, null, null)
        } catch (e: IOException) {
            files.delete(at, null, null)
            throw e
        }
    }
}
