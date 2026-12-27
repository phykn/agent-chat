package chat.agent.phone

import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import android.webkit.RenderProcessGoneDetail
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import java.io.ByteArrayInputStream
import java.util.concurrent.CompletableFuture
import java.util.concurrent.TimeUnit

/** The files of the page and the pictures come from the shelf of this phone, or else from the Mac. Links open in the browser. */
class Pages(private val window: Activity, private val app: App, private val within: Long) : WebViewClient() {
    override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? {
        val url = request.url
        if (url.host != Uri.parse(HOME).host) return null
        val name = url.lastPathSegment ?: "index.html"
        var policy = ""
        val body = if (url.path.orEmpty().startsWith("/picture/")) {
            val got = CompletableFuture<ByteArray?>()
            app.picture(name, within, got::complete)
            try { got.get(60, TimeUnit.SECONDS) } catch (e: Exception) { null }
        } else app.shelf.file(name)?.let { policy = it.first; it.second }
        val end = name.substringAfterLast('.')
        return WebResourceResponse(TYPES[end] ?: "image/$end", "utf-8", if (body == null) 404 else 200, if (body == null) "Not Here" else "Here",
            // Nothing of the chat goes into the WebView's own cache, where it would lie open.
            mapOf("Cache-Control" to "no-store", "Content-Security-Policy" to policy, "X-Content-Type-Options" to "nosniff"), ByteArrayInputStream(body ?: ByteArray(0)))
    }

    override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
        val url = request.url
        if (url.host == Uri.parse(HOME).host) return false
        if (url.scheme in listOf("https", "http", "mailto")) try { window.startActivity(Intent(Intent.ACTION_VIEW, url)) } catch (e: ActivityNotFoundException) { }
        return true
    }

    override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
        // Mostly Android needed its memory while the app was closed. The next opening builds the window anew.
        if (app.isOpen) window.recreate() else window.finish()
        return true
    }

    companion object {
        /** Where the page is for the WebView, though nothing is there: all comes through this. */
        const val HOME = "https://chat.agent.invalid/"
        private val TYPES = mapOf("html" to "text/html", "css" to "text/css", "js" to "text/javascript")
    }
}
