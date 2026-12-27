package chat.agent.phone

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Paint
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.util.TypedValue
import android.widget.Toast
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.RemoteInput
import androidx.core.content.ContextCompat
import androidx.core.graphics.drawable.toBitmap
import chat.agent.phone.Outbox.Companion.isRefused
import chat.agent.phone.Outbox.Companion.number
import org.json.JSONObject
import java.util.UUID

/** Tells the owner of messages that are for them, while they do not look at the chat. The hub says which these are ("news"). */
class News(private val app: App) {
    private val board = NotificationManagerCompat.from(app)
    private val manager = app.getSystemService(NotificationManager::class.java)
    private val main = Handler(Looper.getMainLooper())

    init {
        manager.createNotificationChannel(NotificationChannel("news", app.getString(R.string.channel_news), NotificationManager.IMPORTANCE_HIGH))
        // A dot on the app's icon says that a message waits, and this one always stands there. Android does not change that in a
        // channel that is there already: "line" had the dot.
        manager.deleteNotificationChannel("line")
        manager.createNotificationChannel(NotificationChannel("line2", app.getString(R.string.channel_line), NotificationManager.IMPORTANCE_MIN).apply { setShowBadge(false) })
    }

    /** What stands there as long as the app waits for messages. */
    fun standing(): Notification = NotificationCompat.Builder(app, "line2").setSmallIcon(R.drawable.mark).setContentTitle(app.getString(when {
        // Without notifications the app stays only to send what is left.
        !app.wantsNews() -> R.string.not_sent
        app.line.state == State.NO_MAC -> R.string.off
        app.line.state == State.NO_NET -> R.string.no_net
        app.line.state == State.NO_WAY -> R.string.no_way
        app.line.state == State.BUSY -> R.string.busy
        app.line.state == State.NO_RELAY -> R.string.no_relay
        else -> R.string.on
    })).setContentIntent(openWindow(0)).setOngoing(true).setShowWhen(false).setGroup("line").build()

    fun stands(state: State) {
        if (state.isFinal) return
        val isThere = manager.activeNotifications.any { it.id == 1 && it.tag == null }
        if (isThere && state != State.TRYING && state != State.OFF && isAllowed()) board.notify(1, standing())
    }

    /** What the Mac says to a closed app (/api/news). */
    fun heard(said: JSONObject) {
        // Read on the Mac.
        if (said.has("seen")) return clear(said.getLong("seen"))
        if (said.optBoolean("cleared")) return clear()
        // What was read on the Mac while there was no line.
        if (said.has("read")) clear(said.getLong("read"))
        app.kept.told = said.getLong("last")
        if (app.isWatched || !app.kept.notify || !isAllowed()) return
        val new = said.getJSONArray("news").let { List(it.length()) { i -> it.getJSONObject(i) } }
        // Many at once, after a long time without a connection, are not worth a card each. What somebody asks is.
        val single = if (new.size > MOST) new.filter { it.optBoolean("asks") }.takeLast(MOST) else new
        val others = new - single.toSet()
        if (others.isNotEmpty()) show(others.last(), first = others.first().getLong("id"), count = others.size)
        single.forEach { show(it) }
    }

    /** The owner has begun an update, and Android lets no app open its window by itself. */
    fun updated() {
        if (isAllowed()) board.notify("updated", 0, NotificationCompat.Builder(app, "news").setSmallIcon(R.drawable.mark).setAutoCancel(true)
            .setContentTitle(app.getString(R.string.updated)).setContentText(app.getString(R.string.updated_text)).setContentIntent(openWindow(0)).build())
    }

    /* The cards. Each has the number of its message. Several stand in one of their own. */

    /** One that has just come Android itself knows only a moment later. */
    private fun there() = manager.activeNotifications.filter { it.tag == "message" }

    /** What was seen goes. What was not sent stays, unless the phone was cut off (isAll). */
    fun clear(upTo: Long = Long.MAX_VALUE, isAll: Boolean = false) {
        if (upTo == Long.MAX_VALUE) board.cancel("updated", 0)
        sweep(upTo, isAll)
        val last = if (isAll) upTo else minOf(upTo, app.kept.told)
        main.postDelayed({ sweep(last, isAll) }, A_BLINK)
    }

    /** The one that the owner has pressed goes. The others stay until the page has shown their messages, which the Mac tells (heard). */
    fun pressed(first: Long) {
        there().filter { it.notification.extras.getLong("first") == first && !it.notification.extras.getBoolean("unsent") }.forEach { board.cancel(it.tag, it.id) }
        bundle()
    }

    private fun sweep(upTo: Long, isAll: Boolean) {
        val (gone, left) = there().partition { it.id <= upTo && (isAll || !it.notification.extras.getBoolean("unsent")) }
        gone.forEach { board.cancel(it.tag, it.id) }
        if (gone.isNotEmpty()) bundle(left.size)
    }

    fun cancel(one: JSONObject) {
        val id = idOf(one)
        board.cancel("message", id)
        bundle(there().count { it.id != id })
    }

    private fun post(id: Int, note: NotificationCompat.Builder) {
        if (!isAllowed()) return
        board.notify("message", id, note.setGroup("news").build())
        bundle()
    }

    private fun bundle(left: Int = 2) {
        if (left < 2) board.cancel("all", 0)
        main.removeCallbacks(bundling)
        main.postDelayed(bundling, A_BLINK)
    }

    /** By itself Android would put them into one card with the one that stands there always, and pressed, that would lead nowhere. This
     * one leads to the first of them. */
    private val bundling = Runnable {
        val left = there()
        if (left.size < 2) return@Runnable board.cancel("all", 0)
        val count = left.sumOf { it.notification.extras.getInt("count") }
        val first = left.map { it.notification.extras.getLong("first") }.filter { it > 0 }.minOrNull() ?: 0
        board.notify("all", 0, NotificationCompat.Builder(app, "news").setSmallIcon(R.drawable.mark)
            .setContentTitle(if (count > 1) app.getString(R.string.new_messages, count) else app.getString(R.string.not_sent))
            .setGroup("news").setGroupSummary(true).setGroupAlertBehavior(NotificationCompat.GROUP_ALERT_CHILDREN).setOnlyAlertOnce(true)
            .setContentIntent(openWindow(first)).build())
    }

    /** first: the message to which it leads. */
    private fun card(title: String, text: String, first: Long, short: String = text) = NotificationCompat.Builder(app, "news").setSmallIcon(R.drawable.mark)
        .setContentTitle(title).setContentText(short.replace('\n', ' ')).setStyle(NotificationCompat.BigTextStyle().bigText(text))
        .setCategory(NotificationCompat.CATEGORY_MESSAGE).setContentIntent(openWindow(first)).addExtras(Bundle().apply { putLong("first", first) })
        // On the lock screen only that something came, if the phone hides such texts.
        .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)

    private fun face(kind: String) = ContextCompat.getDrawable(app, when (kind) {
        "pickle" -> R.drawable.face_pickle
        "muse" -> R.drawable.face_muse
        "codex" -> R.drawable.face_codex
        else -> R.drawable.face_claude
    })!!.toBitmap(144, 144)

    /** count: so many came at once, and this is the last of them. */
    private fun show(msg: JSONObject, first: Long = msg.getLong("id"), count: Int = 1, picture: Bitmap? = null) {
        val id = msg.getInt("id")
        val sender = msg.getString("sender")
        val said = msg.getString("text")
        val asks = msg.optBoolean("asks")
        val text = (if (sender == HUB) app.getString(R.string.note) else if (asks) Words.inShort(said, LONG) else Words.plain(said)).ifEmpty { app.getString(R.string.picture) }.take(MOST_TEXT)
        val note = card(if (count > 1) app.getString(R.string.new_messages, count) else if (asks) app.getString(R.string.asks, sender) else sender,
            if (count > 1) "$sender: $text" else text, first, if (asks && count == 1) Words.inShort(said, SHORT) else text)
        note.addExtras(Bundle().apply { putInt("count", count) })
        if (sender != HUB) note.setLargeIcon(face(msg.optString("kind")))
        if (picture != null) note.setOnlyAlertOnce(true).setStyle(NotificationCompat.BigPictureStyle().bigPicture(picture).showBigPictureWhenCollapsed(true).setSummaryText(text))
        if (sender != HUB && count == 1) {
            val word = app.getString(R.string.answer)
            val field = RemoteInput.Builder("text").setLabel(word)
            if (asks) field.setChoices(Words.choices(said, app.getString(R.string.yes)).takeIf(::fit).orEmpty().toTypedArray())
            note.addAction(NotificationCompat.Action.Builder(0, word, toAnswer("answer-$id", PendingIntent.FLAG_MUTABLE) { putExtra("id", id) })
                .addRemoteInput(field.build()).setAllowGeneratedReplies(false).setAuthenticationRequired(true).build())
        }
        post(id, note)
        // Its picture comes after it. Beside a long text there is no room for one.
        if (picture == null && count == 1 && !msg.isNull("small") && text.length < 100) app.picture(msg.getString("small"), 0) { body ->
            val got = body?.let { BitmapFactory.decodeByteArray(it, 0, it.size) }
            if (got != null) main.post { if (there().any { it.id == id }) show(msg, picture = got) }
        }
    }

    /** Android puts them into one row, two lines each, and leaves out without a word what has no room there. Some of them would look like
     * all that there is, so then the card has none, and the chat has them. */
    private fun fit(choices: List<String>): Boolean {
        val screen = app.resources.displayMetrics
        val paint = Paint().apply { textSize = TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_SP, 14f, screen) }
        return choices.size < 2 || choices.sumOf { paint.measureText(it) / 2.0 / screen.density + 40 } - 8 <= screen.widthPixels / screen.density - 100
    }

    /** An answer has the card of its message. */
    private fun idOf(one: JSONObject) = one.optInt("reply_to").takeIf { it > 0 } ?: (-1 - (one.number.hashCode() and 0xffffff))

    /** more: what stands below the text if the card is unfolded. */
    private fun own(one: JSONObject, title: Int, more: Int? = null): NotificationCompat.Builder {
        val text = one.getString("text")
        return card(app.getString(title), if (more == null) text else "$text\n\n${app.getString(more)}", one.optLong("reply_to"), text).setOnlyAlertOnce(true)
            .addExtras(Bundle().apply { putBoolean("unsent", true) })
    }

    /** What the owner has written and the Mac does not have yet. It goes out by itself; pressed, it stands in the message box. */
    fun unsent(one: JSONObject, isLoud: Boolean) {
        val again = toAnswer("again-${one.number}", PendingIntent.FLAG_IMMUTABLE) { putExtra("once", one.number) }
        val note = (if (one.isRefused) own(one, R.string.held, R.string.settled) else own(one, R.string.not_sent, R.string.waits)).setSilent(!isLoud).setOnlyAlertOnce(!isLoud)
            .addAction(NotificationCompat.Action.Builder(0, app.getString(if (one.isRefused) R.string.send_anyway else R.string.send_now), again).setAuthenticationRequired(true).build())
        post(idOf(one), note)
    }

    /** Without a new card Android would show the answer as if it were still on its way, and keep it there for good. */
    fun sending(one: JSONObject) = post(idOf(one), own(one, R.string.sending).setSilent(true))
    fun sent(one: JSONObject) = post(idOf(one), own(one, R.string.sent).setSilent(true).setTimeoutAfter(A_MOMENT).addExtras(Bundle().apply { putBoolean("unsent", false) }))

    /** Whether Android lets them through: it can block those of an app, and also one kind of them. */
    fun isAllowed() = board.areNotificationsEnabled() && board.getNotificationChannel("news")?.importance != NotificationManager.IMPORTANCE_NONE &&
        (Build.VERSION.SDK_INT < 33 || ContextCompat.checkSelfPermission(app, Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED)

    private fun toAnswer(what: String, how: Int, more: Intent.() -> Unit) =
        PendingIntent.getBroadcast(app, 0, Intent(app, Answer::class.java).setAction(what).apply(more), how or PendingIntent.FLAG_UPDATE_CURRENT)

    /** 0: only the chat. */
    private fun openWindow(id: Long) = PendingIntent.getActivity(app, 0, Intent(app, MainActivity::class.java).setAction("open-$id").putExtra("id", id),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

    private companion object {
        const val HUB = "Agent Chat"
        const val MOST = 5
        const val MOST_TEXT = 500
        /** What a card has room for when it is folded and when it is not. */
        const val SHORT = 50
        const val LONG = 300
        const val A_BLINK = 200L
        const val A_MOMENT = 2_000L
    }
}

/** What the owner wrote or chose in a notification, or a press on what was not sent. */
class Answer : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val app = context.applicationContext as App
        val text = RemoteInput.getResultsFromIntent(intent)?.getCharSequence("text")?.toString()?.trim().orEmpty()
        val before = intent.getStringExtra("once")?.let { app.outbox.find(it) }
        if (before == null && text.isEmpty()) return
        val one = before ?: JSONObject().put("text", text).put("reply_to", intent.getIntExtra("id", 0)).put("once", UUID.randomUUID().toString())
        val waits = goAsync()
        var isOver = false
        fun end(isSent: Boolean) {
            // An open page may have it by now.
            if (isSent) app.news.sent(one) else if (app.outbox.find(one.number) != null && !one.isRefused) app.news.unsent(one, isLoud = false)
            if (isOver) return
            isOver = true
            if (!isSent && !one.isRefused) Toast.makeText(app, "${app.getString(R.string.not_sent)}. ${app.getString(if (app.line.state == State.NO_NET) R.string.no_net else R.string.no_mac)}.", Toast.LENGTH_LONG).show()
            waits.finish()
        }
        // Android gives a receiver no more than ten seconds. What takes longer goes on without it.
        Handler(Looper.getMainLooper()).postDelayed({ end(false) }, 9_000)
        app.news.sending(one)
        // What was refused as late goes now because the owner says so.
        app.outbox.send(one, isLate = before != null && !before.isRefused, wait = 8_000, done = ::end)
    }
}
