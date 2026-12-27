package chat.agent.phone

import android.app.AlarmManager
import android.app.Application
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import okhttp3.OkHttpClient
import org.json.JSONObject
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread

/** Holds what the window and the notifications share: the connection to the Mac. */
class App : Application(), Around {
    lateinit var kept: Kept
    lateinit var shelf: Shelf
    lateinit var line: Line
    lateinit var news: News
    lateinit var outbox: Outbox
    lateinit var updates: Updates
    private val main = Handler(Looper.getMainLooper())
    private lateinit var lock: PowerManager.WakeLock

    /** The window, while there is one; whether it is open; and whether the owner looks at the chat there. */
    var window: MainActivity? = null
    @Volatile var isOpen = false
    var isWatched = false

    /** What the page remembers by itself. It says so at each letter; written down is the last of it. */
    val memory get() = noted ?: shelf.memory.orEmpty()
    @Volatile private var noted: String? = null
    private val writeDown = Runnable {
        shelf.memory = noted
        noted = null
    }

    /** The lock, until the owner has been away for a minute. Kept here, as the window is made anew when the phone turns dark. */
    var isUnlocked = false
    var leftAt = 0L

    override fun onCreate() {
        super.onCreate()
        lock = getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "agent-chat:line").apply { setReferenceCounted(false) }
        kept = Kept(this)
        shelf = Shelf(filesDir, cacheDir) { kept.code?.secret }
        news = News(this)
        outbox = Outbox(this)
        updates = Updates(this)
        // A try whose answer never comes ends too. An open connection may be silent as long as it likes.
        line = Line(this, OwnThread("line"), OkHttpClient.Builder().callTimeout(15, TimeUnit.SECONDS).build())
        watchNetworks()
        // Beside the window, which takes a moment to be built.
        thread {
            if (stays()) connect()
            shelf.tidy()
        }
    }

    fun remember(text: String) {
        noted = text
        main.removeCallbacks(writeDown)
        main.postDelayed(writeDown, A_MOMENT)
    }

    private fun watchNetworks() {
        val networks = getSystemService(ConnectivityManager::class.java)
        if (networks.activeNetwork == null) line.lost()
        networks.registerDefaultNetworkCallback(object : ConnectivityManager.NetworkCallback() {
            // Also once it is lost: what comes then may be another one.
            private var last: Network? = null
            override fun onAvailable(network: Network) {
                if (last != null && last != network) line.moved() else line.found()
                last = network
                line.leadsOut = false
            }
            override fun onCapabilitiesChanged(network: Network, can: NetworkCapabilities) {
                val now = can.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED)
                val before = line.leadsOut
                line.leadsOut = now
                if (now && !before) line.found()
            }
            override fun onLost(network: Network) = line.lost()
        })
    }

    /** Whether messages are to come while the window is closed. */
    fun wantsNews() = kept.notify && kept.hasCode && news.isAllowed()

    /** Whether the connection stays while the window is closed: for them, or until what was not sent yet is on the Mac. */
    fun stays() = wantsNews() || kept.hasCode && outbox.waits

    /** Connected while the window is open, and with notifications always. */
    fun connect() {
        val code = kept.code ?: return
        if (wantsNews()) line.follow("news", { "/api/news" + if (kept.told < 0) "" else "?after=${kept.told}" }) { said -> main.post { news.heard(JSONObject(said)) } }
        else line.leave("news")
        if (!stays()) LineService.stop(this) else if (!line.state.isFinal) LineService.start(this)
        line.open(code)
    }

    /** Something has gone out, and there may be nothing more to stay for. */
    fun settle() {
        if (stays()) return
        LineService.stop(this)
        if (!isOpen) line.close()
    }

    /** The window is open: all that happens goes there. */
    fun open() {
        isOpen = true
        connect()
        line.follow("events", { "/api/events" }) { said -> main.post { window?.heard(said) } }
        line.check()
        line.watch(true)
        if (line.state == State.UP) renewPage()
    }

    /** It is closed: from now on only what the owner is told of wakes the phone. */
    fun rest() {
        isOpen = false
        line.leave("events")
        line.watch(false)
        if (!stays()) line.close()
    }

    /** isForGood: not if the same code has just been scanned once more. */
    fun disconnect(isForGood: Boolean = true) {
        kept.take(null)
        line.close(isForGood)
        LineService.stop(this)
        forget()
    }

    /** Nothing of the chat stays on a phone that is cut off: it may be a lost one. */
    private fun forget() {
        window?.forgetPage()
        main.removeCallbacks(writeDown)
        noted = null
        outbox.clear()
        shelf.clear()
        news.clear(isAll = true)
    }

    override fun changed(state: State) {
        main.post {
            if (state == State.CUT_OFF) forget()
            // It waits for nothing more until the owner does something here.
            if (state.isFinal) LineService.stop(this)
            if (state == State.UP && stays()) LineService.start(this)
            if (state == State.UP && isOpen) renewPage()
            if (state == State.UP) outbox.sendAll()
            window?.show()
            news.stands(state)
        }
    }

    /** Brings the page up to date, if the Mac has another one: at first, and after an update there. */
    private fun renewPage() = line.ask("GET", "/page.zip?have=${shelf.version}") { said ->
        if (said.status == 200) {
            shelf.keepPage(said.body)
            main.post { window?.renew() }
        // The page here is right, but the window may have lost it.
        } else if (said.status == 304) main.post { window?.loadIfEmpty() }
    }

    /** One of the chat, from here or from the Mac; null if it does not come. */
    fun picture(name: String, wait: Long, done: (ByteArray?) -> Unit) {
        shelf.picture(name)?.let { return done(it) }
        line.ask("GET", "/picture/$name", wait = wait) { said ->
            if (said.status == 200) shelf.keepPicture(name, said.body)
            done(said.body.takeIf { said.status == 200 })
        }
    }

    override fun brings(version: Long) { main.post { updates.heard(version) } }

    override fun ringIn(wait: Long?) {
        val alarms = getSystemService(AlarmManager::class.java)
        val bell = PendingIntent.getBroadcast(this, 0, Intent(this, Wake::class.java), PendingIntent.FLAG_IMMUTABLE)
        if (wait == null) return alarms.cancel(bell)
        val at = SystemClock.elapsedRealtime() + wait
        if (Build.VERSION.SDK_INT < 31 || alarms.canScheduleExactAlarms()) alarms.setExactAndAllowWhileIdle(AlarmManager.ELAPSED_REALTIME_WAKEUP, at, bell)
        else alarms.setAndAllowWhileIdle(AlarmManager.ELAPSED_REALTIME_WAKEUP, at, bell)
    }

    override fun stayAwake(wait: Long) {
        // While the window is open, the screen is on.
        if (wait > 0 && !isOpen) lock.acquire(wait) else if (lock.isHeld) lock.release()
    }

    private companion object { const val A_MOMENT = 500L }
}

/** The phone was started, the app updated, or it is time to see to the connection. */
class Wake : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val app = context.applicationContext as App
        if (intent.action == Intent.ACTION_MY_PACKAGE_REPLACED && app.kept.reopen) {
            app.kept.reopen = false
            if (!app.isOpen) app.news.updated()
        }
        if (!app.stays() || app.line.state.isFinal) return
        // Until the line itself has said how long.
        app.stayAwake(Line.TELL)
        app.connect()
        app.line.ring()
    }
}

/** A thread that does one thing after the other. */
private class OwnThread(name: String) : Hand {
    private val handler = Handler(HandlerThread(name).apply { start() }.looper)
    override val now get() = SystemClock.elapsedRealtime()
    override fun post(act: () -> Unit) { handler.post(act) }
    override fun later(what: Any?, wait: Long, act: () -> Unit) { handler.postAtTime(act, what, SystemClock.uptimeMillis() + wait) }
    override fun forget(what: Any) = handler.removeCallbacksAndMessages(what)
}
