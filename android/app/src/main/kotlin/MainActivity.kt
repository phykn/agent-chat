package chat.agent.phone

import android.Manifest
import android.animation.ValueAnimator
import android.annotation.SuppressLint
import android.app.AlertDialog
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Intent
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.graphics.drawable.ColorDrawable
import android.graphics.drawable.LayerDrawable
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.os.SystemClock
import android.provider.Settings
import android.view.Gravity
import android.view.View
import android.view.ViewTreeObserver
import android.view.WindowManager
import android.webkit.JavascriptInterface
import android.webkit.WebView
import android.widget.FrameLayout
import android.widget.TextView
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.biometric.BiometricManager
import androidx.biometric.BiometricManager.Authenticators.BIOMETRIC_WEAK
import androidx.biometric.BiometricManager.Authenticators.DEVICE_CREDENTIAL
import androidx.biometric.BiometricPrompt
import androidx.core.content.ContextCompat
import androidx.core.view.WindowCompat
import androidx.fragment.app.FragmentActivity
import com.google.zxing.client.android.Intents
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions
import org.json.JSONObject

/**
 * The window: the page of the Mac in a WebView, which gets all that it shows through the connection (Line), and a cover over it
 * for what the page cannot say: no code yet, locked, or no Mac.
 */
class MainActivity : FragmentActivity() {
    private val app get() = application as App
    private lateinit var all: FrameLayout
    private lateinit var web: WebView
    private lateinit var cover: Cover
    private lateinit var room: Room
    private val gallery by lazy { Gallery(this, app) }
    private var asked: AlertDialog? = null
    private var shaded = "" // what covers the page: "sheet", "large" or nothing
    private var isReady = false // the page has started
    private var isLoaded = false // and has the chat
    private var isDrawn = false // and shows it
    private var isFresh = false // as it is now, since the window was opened last
    private var until = 0L // so long the owner sees nothing before that
    private var isAsking = false
    private var wanted = 0L // the message to which a notification leads
    private var cameFor = 0L // the same, until its notification is gone
    private var tryingUntil = 0L // the owner has just pressed "Try Again"
    private var isAllowing = false // the owner is in the settings of Android to let this app update itself

    private val scan = registerForActivityResult(ScanContract()) { scanned ->
        if (scanned.contents != null) if (Code.from(scanned.contents) == null) refuse(scanned.contents) else pair(scanned.contents)
        else if (scanned.originalIntent?.hasExtra(Intents.Scan.MISSING_CAMERA_PERMISSION) == true) ask(R.string.no_camera, R.string.open_settings) {
            startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName")))
        }
    }
    private val listening by lazy { Listening(this, { id, level -> if (isReady) call("agentChat.loud($id, $level)") }) { id, text, how -> if (isReady) call("agentChat.hears($id, ${JSONObject.quote(text)}, ${JSONObject.quote(how)})") } }
    private var wantsToSay: Pair<Int, String>? = null // what the page wants to hear once Android has allowed it
    private val allowListening = registerForActivityResult(ActivityResultContracts.RequestPermission()) { isAllowed ->
        val (id, language) = wantsToSay ?: return@registerForActivityResult
        wantsToSay = null
        if (isAllowed) listening.start(id, language) else listening.refuse(id, "denied")
    }

    /** what: a number and a language, or nothing to stop. */
    private fun listen(what: JSONObject?) {
        wantsToSay = null
        if (what == null) return listening.stop()
        val id = what.getInt("id")
        val language = what.getString("language")
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) return listening.start(id, language)
        wantsToSay = id to language
        allowListening.launch(Manifest.permission.RECORD_AUDIO)
    }

    private var allowAskedAt = 0L
    private val allow = registerForActivityResult(ActivityResultContracts.RequestPermission()) { isAllowed ->
        if (isAllowed) {
            app.connect()
            offerBattery()
        }
        // Android asks twice at most. After that it says no by itself, and only its own settings help.
        else if (SystemClock.elapsedRealtime() - allowAskedAt < AT_ONCE && isLoaded) openNotificationSettings()
        sayPhone()
    }

    private fun askForNews() {
        if (Build.VERSION.SDK_INT < 33) return
        allowAskedAt = SystemClock.elapsedRealtime()
        allow.launch(Manifest.permission.POST_NOTIFICATIONS)
    }

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        WindowCompat.setDecorFitsSystemWindows(window, false)
        build()
        paint()
        // The same picture stands below it (draw).
        if (Build.VERSION.SDK_INT >= 31) splashScreen.setOnExitAnimationListener { it.remove() }
        // Made anew, as in another language, it has done already what it was opened for.
        if (state == null) {
            take(intent)
            app.updates.letGo()
        } else isAllowing = state.getBoolean("allowing")
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                if (cover.visibility == View.VISIBLE || !isReady) return moveAside()
                web.evaluateJavascript("agentPhonePage.back()") { if (it != "true") moveAside() }
            }
        })
    }

    /** Android ends an app when it is allowed to install others, and builds its window anew. */
    override fun onSaveInstanceState(state: Bundle) {
        super.onSaveInstanceState(state)
        state.putBoolean("allowing", isAllowing)
    }

    private fun moveAside() { moveTaskToBack(true) }

    /** The chat that is kept here stands after a moment, and is the first that the owner sees. When the app starts, the picture with which
     * Android does so stays until then. When it only comes back, Android shows how it looked last until it draws again. */
    private fun isWaiting() = !isFresh && app.kept.hasCode && !isLocked() && app.shelf.hasChat && SystemClock.uptimeMillis() < until

    private fun waitForChat() {
        if (!isDrawn || !isWaiting()) return
        whenDrawn { isFresh = true }
        all.viewTreeObserver.addOnPreDrawListener(object : ViewTreeObserver.OnPreDrawListener {
            override fun onPreDraw(): Boolean {
                if (isWaiting()) return false
                all.viewTreeObserver.removeOnPreDrawListener(this)
                return true
            }
        })
    }

    /** What stands in the page is drawn a moment later. */
    private fun whenDrawn(act: () -> Unit) = web.postVisualStateCallback(0, object : WebView.VisualStateCallback() {
        override fun onComplete(id: Long) = act()
    })

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        take(intent)
        catchUp()
    }

    /** The phone turns dark or light, also by itself in the evening, or the owner makes its text larger: what is open stays. */
    override fun onConfigurationChanged(now: Configuration) {
        super.onConfigurationChanged(now)
        paint()
        if (isReady) call("agentChat.zoom()")
    }

    /** A notification leads to its message; a code that another app has scanned comes as an address. */
    private fun take(intent: Intent) {
        // Android hands the old one over again when the app is opened from the list of recent ones.
        if (intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY != 0) return
        wanted = intent.getLongExtra("id", 0)
        cameFor = wanted
        val code = intent.dataString ?: return
        if (Code.from(code) == null) return refuse(code)
        ask(R.string.connect_sure, R.string.connect) { pair(code) }
    }

    override fun onStart() {
        super.onStart()
        app.window = this
        if (app.isUnlocked && SystemClock.elapsedRealtime() - app.leftAt > Kept.AWAY * 1_000) app.isUnlocked = false
        until = SystemClock.uptimeMillis() + if (isDrawn) AT_ONCE else SOON_THERE
        if (!isDrawn) all.postDelayed(::draw, SOON_THERE)
        web.resumeTimers()
        web.onResume()
        app.open()
        letIn()
        if (isReady) {
            sayLine()
            catchUp()
        } else load()
        draw()
    }

    override fun onResume() {
        super.onResume()
        if (letIn()) {
            draw()
            catchUp()
        }
        waitForChat()
        app.isWatched = !isLocked() && app.kept.hasCode
        clearNews()
        sayWatched()
        if (isLocked() && app.kept.hasCode && !isAsking) unlock()
        // The owner may come from the settings of Android.
        if (isAllowing) {
            isAllowing = false
            if (app.updates.mayInstall()) app.updates.take()
        } else offerUpdate()
        sayPhone()
    }

    /** What the notifications say stands in the chat now. Without a line it may not be there yet, and they are all there is to read. */
    private fun clearNews() {
        val first = cameFor
        cameFor = 0
        if (app.isWatched && app.line.state == State.UP) if (first > 0) app.news.pressed(first) else app.news.clear()
    }

    override fun onPause() {
        listening.end()
        app.isWatched = false
        sayWatched()
        super.onPause()
    }

    override fun onStop() {
        app.leftAt = SystemClock.elapsedRealtime()
        isFresh = false
        if (isReady) call("agentPhonePage.rest()")
        web.onPause()
        web.pauseTimers()
        app.rest()
        super.onStop()
    }

    override fun onDestroy() {
        if (app.window === this) app.window = null
        asked?.dismiss()
        web.destroy()
        super.onDestroy()
    }

    /* What the connection says */

    fun show() {
        sayLine()
        draw()
    }

    /** Why there is no connection, and what helps. */
    private fun why(): Pair<Int, Int>? = when (app.line.state) {
        State.NO_MAC -> R.string.no_mac to R.string.no_mac_text
        State.NO_NET -> R.string.no_net to R.string.no_net_text
        State.NO_WAY -> R.string.no_way to R.string.no_way_text
        State.BUSY -> R.string.busy to R.string.busy_text
        State.OTHER -> R.string.other to R.string.other_text
        State.CUT_OFF -> R.string.cut_off to R.string.cut_off_text
        State.NO_RELAY -> R.string.no_relay to R.string.no_relay_text
        else -> null
    }

    private val again get() = if (app.line.state == State.OTHER) R.string.use_here else R.string.again

    /** The page says it, above everything else. now: at once, since it does not pass by itself. */
    private fun sayLine() {
        if (!isReady) return
        val why = why()?.let { (what, more) ->
            JSONObject().put("what", getString(what)).put("more", getString(more)).put("again", getString(again)).put("now", app.line.state.isFinal)
        }
        call("agentPhonePage.line(${app.line.state == State.UP}, $why, ${app.line.talks})")
    }

    /** What comes while the owner looks at something else is new to them. */
    private fun sayWatched() { if (isReady) call("agentPhonePage.left(${!app.isWatched})") }

    /** What the page's settings show of this phone. */
    fun sayPhone() {
        if (!isReady) return
        val how = JSONObject().put("notify", app.kept.notify).put("allowed", app.news.isAllowed()).put("saves", isHeldBack())
            .put("lock", app.kept.lock).put("canLock", canLock()).put("own", app.updates.own).put("newest", app.updates.other).put("update", app.updates.state)
        call("agentPhonePage.phone($how)")
    }

    fun heard(said: String) {
        if (isReady) call("agentPhonePage.says(${JSONObject.quote(said)})")
    }

    /** within: how long the keyboard takes to come or go. */
    private fun sayKeyboard(within: Long = 0) { if (isReady) call("agentPhonePage.keyboard(${room.keys / resources.displayMetrics.density}, $within)") }

    fun loadIfEmpty() { if (!isReady && web.url != Pages.HOME) load() }

    private fun load() { if (app.kept.hasCode && app.shelf.hasPage) web.loadUrl(Pages.HOME) }

    /** The Mac has another page than this one, which stays until the new one is there. */
    fun renew() {
        listening.end()
        isReady = false
        load()
    }

    private fun call(script: String) = web.evaluateJavascript(script, null)

    /** The page hears what happened without it: what was not sent, what went out meanwhile, and where a notification leads. Returns
     * whether it is there. */
    fun catchUp(): Boolean {
        if (!app.isOpen || !isReady || !isLoaded || isLocked()) return false
        app.outbox.handOver()?.let { (left, gone) -> call("agentPhonePage.takeOver($left, $gone)") }
        if (wanted > 0) call("agentChat.showNews($wanted)")
        wanted = 0
        return true
    }

    /* The lock */

    /** Whoever has just unlocked the phone need not unlock the chat as well. Returns whether this opened it. */
    private fun letIn(): Boolean {
        if (!isLocked() || !app.kept.isOwnerHere()) return false
        app.isUnlocked = true
        return true
    }

    private fun canLock() = BiometricManager.from(this).canAuthenticate(BIOMETRIC_WEAK or DEVICE_CREDENTIAL) == BiometricManager.BIOMETRIC_SUCCESS
    private fun isLocked() = !app.isUnlocked && app.kept.lock && canLock()

    private fun unlock() {
        isAsking = true
        val asked = BiometricPrompt(this, ContextCompat.getMainExecutor(this), object : BiometricPrompt.AuthenticationCallback() {
            override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                isAsking = false
                app.isUnlocked = true
                app.isWatched = true
                clearNews()
                sayWatched()
                draw()
                offerUpdate()
                catchUp()
            }

            override fun onAuthenticationError(code: Int, why: CharSequence) { isAsking = false }
        })
        asked.authenticate(BiometricPrompt.PromptInfo.Builder().setTitle("Agent Chat").setAllowedAuthenticators(BIOMETRIC_WEAK or DEVICE_CREDENTIAL).build())
    }

    /* The code */

    private fun scanCode() = scan.launch(ScanOptions().setDesiredBarcodeFormats(ScanOptions.QR_CODE).setBeepEnabled(false)
        .setOrientationLocked(false).setPrompt(getString(R.string.scan_text))
        // Without the camera this app says itself what to do.
        .addExtra(Intents.Scan.SHOW_MISSING_CAMERA_PERMISSION_DIALOG, false))

    /** Another code than the one for the chat, such as the one beside it that leads to this app. */
    private fun refuse(code: String) {
        ask(if (code.trim().endsWith(".apk")) R.string.app_code else R.string.bad_code, R.string.scan_again) { scanCode() }
    }

    private fun pair(code: String) {
        app.disconnect(isForGood = Code.from(code)?.key != app.kept.code?.key)
        app.kept.take(code.trim())
        app.isUnlocked = true // who scans the code sees the chat on the Mac as well
        app.connect()
        load()
        draw()
        if (Build.VERSION.SDK_INT >= 33 && !app.news.isAllowed()) askForNews() else offerBattery()
    }

    /* What Android has to allow */

    private fun setNotify(on: Boolean) {
        app.kept.notify = on
        app.connect()
        if (!on || app.news.isAllowed()) return
        if (Build.VERSION.SDK_INT >= 33 && ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) askForNews()
        else openNotificationSettings()
    }

    private fun openNotificationSettings() = startActivity(Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, packageName))

    /** Without a yes to this Android cuts the connection while the phone lies still. */
    private fun isHeldBack() = !getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(packageName)

    /** What Android asks then says nothing of why. */
    private fun offerBattery() {
        if (app.kept.notify && isHeldBack()) ask(R.string.battery_text, R.string.next, R.string.later, R.string.battery, ::askForBattery)
    }

    @SuppressLint("BatteryLife")
    private fun askForBattery() = startActivity(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName")))

    /** Once for each version. Not when the owner has come for a message. */
    private fun offerUpdate() {
        val kept = app.kept
        if (!app.updates.isThere || app.updates.goesAlone || kept.offered == kept.newest || !kept.hasCode || isLocked() || wanted > 0) return
        kept.offered = kept.newest
        update()
    }

    private fun update() {
        if (app.updates.mayInstall()) return ask(R.string.update_text, R.string.update_now, R.string.later, R.string.update, app.updates::take)
        ask(if (Build.VERSION.SDK_INT >= 31) R.string.update_allow else R.string.update_allow_old, R.string.next, R.string.later, R.string.update) {
            isAllowing = true
            startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:$packageName")))
        }
    }

    fun forgetPage() {
        listening.end()
        isReady = false
        isLoaded = false
        isDrawn = false
        shade("")
        web.loadUrl("about:blank")
        web.clearHistory()
        // Pictures too.
        web.clearCache(true)
    }

    /* What is drawn */

    private fun draw() {
        val state = app.line.state
        val hasCode = app.kept.hasCode
        guard()
        // Without that a new code is needed, which the page cannot scan. The chat stays: the connection may be there again.
        val hides = !hasCode || isLocked() || !isDrawn || state == State.NO_RELAY
        cover.visibility = if (hides) View.VISIBLE else View.GONE
        val waits = !isDrawn && isWaiting()
        cover.isEmpty = waits
        all.foreground = if (!waits) null else LayerDrawable(arrayOf(getDrawable(R.drawable.start))).apply {
            // Where Android shows it, and as large.
            val size = (288 * resources.displayMetrics.density).toInt()
            setLayerGravity(0, Gravity.CENTER)
            setLayerSize(0, size, size)
        }
        // While it loads, it is drawn under the cover, so that it stands when that goes.
        web.visibility = if (!hasCode || isLocked()) View.INVISIBLE else View.VISIBLE
        web.importantForAccessibility = if (hides) View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS else View.IMPORTANT_FOR_ACCESSIBILITY_AUTO
        if (!hides) {
            if (!web.hasFocus()) web.requestFocus()
            return
        }
        // What was pressed shows for a moment, also if it fails at once.
        val why = if (SystemClock.uptimeMillis() < tryingUntil) null else why()
        val (what, more) = when {
            !hasCode -> R.string.welcome to R.string.welcome_text
            isLocked() -> R.string.locked to null
            else -> why ?: (R.string.trying to null)
        }
        cover.says(what, more)
        val needsCode = !hasCode || state == State.CUT_OFF || state == State.NO_RELAY
        if (hasCode && isLocked()) {
            cover.first.does(R.string.unlock, ::unlock)
            cover.second.does(null) {}
        } else if (needsCode) {
            cover.first.does(R.string.scan, ::scanCode)
            cover.second.does(if (state == State.NO_RELAY && hasCode) again else null, ::tryAgain)
        } else {
            cover.first.does(if (why == null) null else again, ::tryAgain)
            cover.second.does(if (state == State.NO_MAC) R.string.scan_again else null, ::scanCode)
        }
    }

    private fun tryAgain() {
        tryingUntil = SystemClock.uptimeMillis() + A_LOOK
        all.postDelayed(::draw, A_LOOK)
        app.line.tryAgain()
        draw()
    }

    private fun ask(what: Int, yes: Int, no: Int = R.string.cancel, title: Int? = null, act: () -> Unit) {
        // One question at a time.
        asked?.dismiss()
        val next = AlertDialog.Builder(this).setMessage(whole(what)).setNegativeButton(no, null).setPositiveButton(yes) { _, _ -> act() }
        title?.let(next::setTitle)
        asked = next.show().apply { findViewById<TextView>(android.R.id.message)?.contentDescription = getString(what) }
    }

    /** With the lock on, neither the list of recent apps nor a screenshot shows the chat. */
    private fun guard() {
        val on = app.kept.lock && app.kept.hasCode && canLock()
        window.setFlags(if (on) WindowManager.LayoutParams.FLAG_SECURE else 0, WindowManager.LayoutParams.FLAG_SECURE)
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun build() {
        web = WebView(this).apply {
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.allowFileAccess = false
            settings.allowContentAccess = false
            // The page itself makes its text as large as the owner has set it for the phone.
            settings.textZoom = 100
            // While the app is closed, Android may take the page's memory for something else.
            setRendererPriorityPolicy(WebView.RENDERER_PRIORITY_IMPORTANT, true)
            addJavascriptInterface(Page(), "agentPhone")
            webViewClient = Pages(this@MainActivity, app, SOON)
            // A link can be passed on or copied. On anything else a long press marks a word, which the page does itself.
            setOnLongClickListener {
                val link = hitTestResult.takeIf { it.type == WebView.HitTestResult.SRC_ANCHOR_TYPE }?.extra
                if (link != null) startActivity(Intent.createChooser(Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, link), null))
                link != null
            }
        }
        cover = Cover(this)
        all = FrameLayout(this).apply { addView(web); addView(cover) }
        setContentView(all)
        // Android would lay a light strip of its own behind its three buttons, also over a dark picture.
        window.isNavigationBarContrastEnforced = false
        room = Room(all, ::sayKeyboard)
    }

    /** The colours, by day and by night, and the size of the text. The page has its own for all of it. */
    private fun paint() {
        val paper = getColor(R.color.paper)
        web.setBackgroundColor(paper)
        cover.paint(paper, getColor(R.color.ink))
        all.setBackgroundColor(edge(shaded))
        shade(shaded)
    }

    private fun edge(what: String) = getColor(R.color.paper).let { paper ->
        if (what == "large") 0xFF161618.toInt() else if (what == "sheet") androidx.core.graphics.ColorUtils.blendARGB(paper, 0xFF000000.toInt(), SHADE) else paper
    }

    /** The strips behind the clock and the buttons of the phone look like the page beside them, and change as fast. */
    private fun shade(what: String) {
        shaded = what
        val isLarge = what == "large"
        ValueAnimator.ofArgb((all.background as ColorDrawable).color, edge(what)).apply {
            duration = 150
            addUpdateListener { if (shaded == what) all.setBackgroundColor(it.animatedValue as Int) }
        }.start()
        val isDark = resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK == Configuration.UI_MODE_NIGHT_YES
        WindowCompat.getInsetsController(window, all).run { isAppearanceLightStatusBars = !isDark && !isLarge; isAppearanceLightNavigationBars = !isDark && !isLarge }
    }

    /** What the page asks of the app. */
    private inner class Page {
        @JavascriptInterface
        fun ask(id: Int, path: String, body: String) {
            app.line.ask(if (body.isEmpty()) "GET" else "POST", path, body, SOON) { said ->
                runOnUiThread {
                    // Sent in the moment in which the owner put the phone away: it goes on without the page.
                    if (path == "/api/chat" && body.isNotEmpty() && said.status == 0 && !app.isOpen) app.outbox.keep(JSONObject(body), isKnown = false)
                    call("agentPhonePage.answered($id, ${said.status}, ${JSONObject.quote(String(said.body))})")
                }
            }
        }

        /** How large the owner has set the text of the phone. */
        @JavascriptInterface
        fun scale() = resources.configuration.fontScale

        /** Only what the phone does by itself is used, and Android has that since 12. */
        @JavascriptInterface
        fun canListen() = Build.VERSION.SDK_INT >= 31

        /** The chat as it was when the app was closed. */
        @JavascriptInterface
        fun kept() = app.shelf.chat.orEmpty()

        /** Not if the phone was cut off meanwhile. */
        @JavascriptInterface
        fun keep(chat: String) = runOnUiThread { if (isReady) app.shelf.chat = chat }

        @JavascriptInterface
        fun memory() = app.memory

        @JavascriptInterface
        fun remember(text: String) = runOnUiThread { if (isReady) app.remember(text) }

        @JavascriptInterface
        fun tell(said: String) = runOnUiThread {
            val message = JSONObject(said)
            if (message.optBoolean("ready")) {
                isReady = true
                sayWatched()
                sayLine()
                sayPhone()
                sayKeyboard()
                catchUp() // with a chat that is kept here it is loaded first
            }
            if (message.optBoolean("loaded")) {
                isLoaded = true
                catchUp()
                whenDrawn {
                    isDrawn = true
                    isFresh = true
                    draw()
                    reportFullyDrawn()
                }
            }
            if (message.has("copy")) getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText("Agent Chat", message.getString("copy")))
            if (message.has("shade")) shade(message.getString("shade"))
            if (message.optBoolean("again")) app.line.tryAgain()
            if (message.has("listen")) listen(message.optJSONObject("listen"))
            message.optJSONArray("waits")?.let(app.outbox::takeBack)
            if (message.has("picture")) gallery.takeOut(message.getString("picture"), message.getString("type"), message.optString("name"), message.optBoolean("save"), SOON)
            message.optJSONObject("set")?.let { set ->
                if (set.has("notify")) setNotify(set.getBoolean("notify"))
                if (set.has("lock")) {
                    app.kept.lock = set.getBoolean("lock")
                    app.isUnlocked = true
                    guard()
                }
                sayPhone()
            }
            if (message.optString("allow") == "battery") askForBattery()
            if (message.optBoolean("update")) if (app.updates.mayInstall()) app.updates.take() else update()
            if (message.optBoolean("disconnect")) { app.disconnect(); draw() }
            if (message.optBoolean("reload")) renew()
        }
    }

    private companion object {
        /** A gap in the connection that is no longer than this is not worth a word. */
        const val SOON = 8_000L
        const val SOON_THERE = 1_500L
        /** Nobody reads a question and answers it so fast. */
        const val AT_ONCE = 500L
        const val A_LOOK = 1_500L
        const val SHADE = .22f // as ::backdrop in the page
    }
}
