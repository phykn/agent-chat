package chat.agent.phone

import android.Manifest
import android.animation.ValueAnimator
import android.annotation.SuppressLint
import android.app.AlertDialog
import android.content.ClipData
import android.content.ClipboardManager
import android.content.ContentValues
import android.content.Intent
import android.content.pm.PackageManager
import android.content.res.ColorStateList
import android.content.res.Configuration
import android.graphics.drawable.ColorDrawable
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.LayerDrawable
import android.graphics.drawable.RippleDrawable
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Environment
import android.os.PowerManager
import android.os.SystemClock
import android.provider.MediaStore.Images.Media
import android.provider.Settings
import android.view.Gravity
import android.view.View
import android.view.ViewTreeObserver
import android.view.WindowManager
import android.webkit.JavascriptInterface
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.biometric.BiometricManager
import androidx.biometric.BiometricManager.Authenticators.BIOMETRIC_WEAK
import androidx.biometric.BiometricManager.Authenticators.DEVICE_CREDENTIAL
import androidx.biometric.BiometricPrompt
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import androidx.core.graphics.Insets
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsAnimationCompat
import androidx.core.view.WindowInsetsCompat
import androidx.fragment.app.FragmentActivity
import com.google.zxing.client.android.Intents
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions
import org.json.JSONObject
import java.io.ByteArrayInputStream
import java.io.IOException
import java.util.concurrent.CompletableFuture
import java.util.concurrent.TimeUnit

/**
 * The window: the page of the Mac in a WebView, which gets all that it shows through the connection (Line), and a cover over it
 * for what the page cannot say: no code yet, locked, or no Mac.
 */
class MainActivity : FragmentActivity() {
    private val app get() = application as App
    private lateinit var all: FrameLayout
    private lateinit var web: WebView
    private lateinit var cover: ScrollView
    private lateinit var middle: LinearLayout // of it
    private lateinit var ring: ImageView
    private lateinit var title: TextView
    private lateinit var text: TextView
    private lateinit var first: Button
    private lateinit var second: Button
    private var asked: AlertDialog? = null
    private var shaded = "" // what covers the page: "sheet", "large" or nothing
    private var isReady = false // the page has started
    private var isLoaded = false // and has the chat
    private var isDrawn = false // and shows it
    private var isFresh = false // as it is now, since the window was opened last
    private var until = 0L // so long the owner sees nothing before that
    private var isAsking = false
    private var keys = 0 // how high the keyboard is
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
    private fun sayKeyboard(within: Long = 0) { if (isReady) call("agentPhonePage.keyboard(${keys / resources.displayMetrics.density}, $within)") }

    fun loadIfEmpty() { if (!isReady && web.url != HOME) load() }

    private fun load() { if (app.kept.hasCode && app.shelf.hasPage) web.loadUrl(HOME) }

    /** The Mac has another page than this one, which stays until the new one is there. */
    fun renew() {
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
        middle.visibility = if (waits) View.INVISIBLE else View.VISIBLE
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
        title.says(what)
        text.says(more ?: what)
        text.visibility = if (more == null) View.GONE else View.VISIBLE
        fun Button.does(word: Int?, act: () -> Unit) {
            visibility = if (word == null) View.GONE else View.VISIBLE
            word?.let(::setText)
            setOnClickListener { act() }
        }
        val needsCode = !hasCode || state == State.CUT_OFF || state == State.NO_RELAY
        if (hasCode && isLocked()) {
            first.does(R.string.unlock, ::unlock)
            second.does(null) {}
        } else if (needsCode) {
            first.does(R.string.scan, ::scanCode)
            second.does(if (state == State.NO_RELAY && hasCode) again else null, ::tryAgain)
        } else {
            first.does(if (why == null) null else again, ::tryAgain)
            second.does(if (state == State.NO_MAC) R.string.scan_again else null, ::scanCode)
        }
    }

    private fun tryAgain() {
        tryingUntil = SystemClock.uptimeMillis() + A_LOOK
        all.postDelayed(::draw, A_LOOK)
        app.line.tryAgain()
        draw()
    }

    /** Words stay whole at the end of a line, in Korean too: a joiner stands between their letters. */
    private fun whole(id: Int) = getString(id).replace(Regex("(?<=[가-힣])(?=[가-힣.,])"), "\u2060")

    /** Read aloud, it goes without that. */
    private fun TextView.says(id: Int) {
        text = whole(id)
        contentDescription = getString(id)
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
        val dp = resources.displayMetrics.density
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
            webViewClient = Pages()
            // A link can be passed on or copied. On anything else a long press marks a word, which the page does itself.
            setOnLongClickListener {
                val link = hitTestResult.takeIf { it.type == WebView.HitTestResult.SRC_ANCHOR_TYPE }?.extra
                if (link != null) startActivity(Intent.createChooser(Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, link), null))
                link != null
            }
        }
        ring = ImageView(this)
        title = TextView(this).apply { gravity = Gravity.CENTER; setPadding(0, (20 * dp).toInt(), 0, 0) }
        text = TextView(this).apply { alpha = .7f; gravity = Gravity.CENTER; setPadding(0, (10 * dp).toInt(), 0, 0) }
        first = Button(this).apply {
            stateListAnimator = null
            minWidth = (200 * dp).toInt()
            minHeight = (52 * dp).toInt()
        }
        second = Button(this, null, android.R.attr.borderlessButtonStyle).apply { alpha = .7f }
        middle = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setPadding((32 * dp).toInt(), (16 * dp).toInt(), (32 * dp).toInt(), (16 * dp).toInt())
            addView(ring, LinearLayout.LayoutParams((88 * dp).toInt(), (88 * dp).toInt()))
            addView(title)
            addView(text)
            addView(first, LinearLayout.LayoutParams(-2, -2).apply { topMargin = (24 * dp).toInt() })
            addView(second)
        }
        // Large text on a phone that lies has to be scrolled.
        cover = ScrollView(this).apply { isFillViewport = true; addView(middle) }
        all = FrameLayout(this).apply { addView(web); addView(cover) }
        setContentView(all)
        // Android would lay a light strip of its own behind its three buttons, also over a dark picture.
        window.isNavigationBarContrastEnforced = false
        // The page moves along with the keyboard by itself. It gets its new size after the keyboard has come, and before it goes.
        val keyboard = WindowInsetsCompat.Type.ime()
        var within = 0L
        var room: Insets = Insets.NONE
        fun makeRoom() = all.setPadding(room.left, room.top, room.right, room.bottom)
        ViewCompat.setWindowInsetsAnimationCallback(all, object : WindowInsetsAnimationCompat.Callback(DISPATCH_MODE_STOP) {
            override fun onPrepare(moves: WindowInsetsAnimationCompat) { if (moves.typeMask and keyboard != 0) within = moves.durationMillis }
            override fun onProgress(insets: WindowInsetsCompat, moves: List<WindowInsetsAnimationCompat>) = insets
            override fun onEnd(moves: WindowInsetsAnimationCompat) {
                if (moves.typeMask and keyboard == 0) return
                within = 0
                makeRoom()
            }
        })
        ViewCompat.setOnApplyWindowInsetsListener(all) { _, insets ->
            val edges = WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout()
            room = insets.getInsets(edges or keyboard)
            val now = room.bottom - insets.getInsets(edges).bottom
            val comes = now > keys
            if (now != keys) {
                keys = now
                sayKeyboard(within)
            }
            if (within == 0L || !comes) makeRoom()
            WindowInsetsCompat.CONSUMED
        }
    }

    /** The colours, by day and by night, and the size of the text. The page has its own for all of it. */
    private fun paint() {
        val paper = getColor(R.color.paper)
        val ink = getColor(R.color.ink)
        web.setBackgroundColor(paper)
        cover.setBackgroundColor(paper)
        ring.setImageResource(R.drawable.ring)
        for (words in listOf(title, text, second)) words.setTextColor(ink)
        for ((words, size) in listOf(title to 22f, text to 16f, first to 17f, second to 15f)) words.textSize = size
        first.setTextColor(paper)
        first.background = RippleDrawable(ColorStateList.valueOf(0x44888888), GradientDrawable().apply { cornerRadius = 26 * resources.displayMetrics.density; setColor(ink) }, null)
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

    /** Puts a picture of the chat into the gallery of the phone, or hands it to another app: under the name that it has in the chat. */
    private fun takeOut(name: String, type: String, called: String, saves: Boolean) {
        if (!Regex("[\\w.-]+").matches(name) || name.startsWith(".")) return
        val file = "${Words.fileName(called)}.${name.substringAfterLast('.')}"
        app.picture(name, SOON) { body ->
            runOnUiThread {
                try {
                    body ?: throw IOException()
                    if (saves) {
                        save(file, type, body)
                        Toast.makeText(this, R.string.saved, Toast.LENGTH_SHORT).show()
                    } else share(type, FileProvider.getUriForFile(this, "chat.agent.phone.pictures", app.shelf.share(file, body)))
                } catch (e: IOException) { Toast.makeText(this, R.string.no_picture, Toast.LENGTH_LONG).show() }
            }
        }
    }

    private fun share(type: String, uri: Uri) {
        val send = Intent(Intent.ACTION_SEND).setType(type).putExtra(Intent.EXTRA_STREAM, uri).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        send.clipData = ClipData.newRawUri(null, uri)
        startActivity(Intent.createChooser(send, null))
    }

    private fun save(file: String, type: String, body: ByteArray) {
        val row = ContentValues().apply {
            put(Media.DISPLAY_NAME, file)
            put(Media.MIME_TYPE, type)
            put(Media.RELATIVE_PATH, Environment.DIRECTORY_PICTURES + "/Agent Chat")
            put(Media.IS_PENDING, 1)
        }
        val at = contentResolver.insert(Media.EXTERNAL_CONTENT_URI, row) ?: throw IOException()
        try {
            contentResolver.openOutputStream(at).use { (it ?: throw IOException()).write(body) }
            contentResolver.update(at, ContentValues().apply { put(Media.IS_PENDING, 0) }, null, null)
        } catch (e: IOException) {
            contentResolver.delete(at, null, null)
            throw e
        }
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
            message.optJSONArray("waits")?.let(app.outbox::takeBack)
            if (message.has("picture")) takeOut(message.getString("picture"), message.getString("type"), message.optString("name"), message.optBoolean("save"))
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

    /** The files of the page and the pictures come from the shelf of this phone, or else from the Mac. Links open in the browser. */
    private inner class Pages : WebViewClient() {
        override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? {
            val url = request.url
            if (url.host != Uri.parse(HOME).host) return null
            val name = url.lastPathSegment ?: "index.html"
            var policy = ""
            val body = if (url.path.orEmpty().startsWith("/picture/")) {
                val got = CompletableFuture<ByteArray?>()
                app.picture(name, SOON, got::complete)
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
            if (url.scheme in listOf("https", "http", "mailto")) try { startActivity(Intent(Intent.ACTION_VIEW, url)) } catch (e: android.content.ActivityNotFoundException) { }
            return true
        }

        override fun onRenderProcessGone(view: WebView, detail: android.webkit.RenderProcessGoneDetail): Boolean {
            // Mostly Android needed its memory while the app was closed. The next opening builds the window anew.
            if (app.isOpen) recreate() else finish()
            return true
        }
    }

    private companion object {
        /** A gap in the connection that is no longer than this is not worth a word. */
        const val SOON = 8_000L
        const val SOON_THERE = 1_500L
        /** Nobody reads a question and answers it so fast. */
        const val AT_ONCE = 500L
        const val A_LOOK = 1_500L
        val TYPES = mapOf("html" to "text/html", "css" to "text/css", "js" to "text/javascript")
        const val SHADE = .22f // as ::backdrop in the page
        const val HOME = "https://chat.agent.invalid/"
    }
}
