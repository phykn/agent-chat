package chat.agent.phone

import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import okio.ByteString.Companion.toByteString
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.security.GeneralSecurityException
import java.security.SecureRandom
import java.util.zip.InflaterInputStream

/** BUSY: Cloudflare has a problem. NO_WAY: the internet is there, but this network lets nobody through to Cloudflare. OTHER: another phone has the line. CUT_OFF: the code is no longer valid. */
enum class State { OFF, TRYING, UP, NO_MAC, NO_NET, NO_WAY, BUSY, OTHER, NO_RELAY, CUT_OFF;
    /** Only the owner can change this, by a new code or by the button that takes the line back. */
    val isFinal get() = this == OTHER || this == CUT_OFF
}

/** An answer of the hub. status is 0 if none came. */
class Said(val status: Int, val type: String, val body: ByteArray)

/** Does one thing after the other, some of them later. While the phone sleeps, nothing of it happens. */
interface Hand {
    /** The time in milliseconds, which goes on while the phone sleeps. */
    val now: Long
    fun post(act: () -> Unit)
    fun later(what: Any?, wait: Long, act: () -> Unit)
    fun forget(what: Any)
}

/** What the connection needs of the phone. */
interface Around {
    fun changed(state: State)
    /** Calls ring() after so long, also if the phone sleeps then; null: never. A later call takes the place of an earlier one. */
    fun ringIn(wait: Long?)
    /** The phone may not fall asleep for so long; 0: it may. */
    fun stayAwake(wait: Long)
    /** The Mac has this version of the app with it. */
    fun brings(version: Long)
}

/**
 * The connection to the Mac. It stays open while the Mac is off: the Worker says when the Mac comes ("mac") and goes ("no mac"),
 * so the phone need not ask. In a pocket the phone sleeps nearly all the time: only an alarm, a message or a new network wakes it.
 */
class Line(private val around: Around, private val hand: Hand, private val sockets: WebSocket.Factory) {
    private class Asked(val heard: (ByteArray) -> Unit, val done: (Said) -> Unit) {
        var status = 0
        var type = ""
    }

    private class Stream(val path: () -> String, val event: (String) -> Unit) { var id = 0 }

    /** What is to be asked as soon as the Mac is there. */
    private class Waiting(val question: JSONObject, val body: String, val until: Long, val done: (Said) -> Unit)

    private val asked = HashMap<Int, Asked>()
    private val streams = LinkedHashMap<String, Stream>()
    private val waiting = LinkedHashSet<Waiting>()
    private var code: Code? = null
    private var socket: WebSocket? = null
    private var salt = ByteArray(0)
    private var talk: Sealed? = null
    private var count = 0
    private var pause = FIRST_PAUSE
    /** Since when Cloudflare does not know this address, and how often in a row nobody answered at all. */
    private var missedAt = 0L
    private var unheard = 0
    /** Counts the conversations: whoever sees another number may have missed something. */
    @Volatile
    var talks = 0
        private set
    private var heardAt = 0L
    /** How long this network is left alone; how often it has borne that in a row, and how often it has to before it is tried longer. */
    private var beat = BEAT
    private var borne = 0
    private var enough = 1
    /** When a line gave no answer any more. */
    private var doubtedAt = 0L
    private var isPinging = false
    private var isOffline = false
    /** Android says that this network leads to the internet. */
    @Volatile
    var leadsOut = false

    @Volatile
    var state = State.OFF
        private set

    fun open(to: Code) = hand.post {
        if (code == null) {
            code = to
            missedAt = 0
            connect()
        }
    }

    /** isForGood: the owner disconnects this phone. The Mac hears of it, and shows the code for the next one. */
    fun close(isForGood: Boolean = false) = hand.post {
        code = null
        if (isForGood && talk != null) {
            tell(JSONObject().put("id", ++count).put("bye", true))
            // Not cut off like others: what was just said goes out first.
            socket?.close(1000, null)
            socket = null
        }
        drop()
        giveUp()
        become(State.OFF)
        around.ringIn(null)
        around.stayAwake(0)
    }

    /** The window opens: connects now instead of later, or finds out quickly whether the Mac still answers. */
    fun check() = hand.post { look(QUICK) }

    /** The owner has asked for that, so it shows; also if another phone has the line. */
    fun tryAgain() = hand.post {
        if (code == null || state == State.UP) return@post
        pause = FIRST_PAUSE
        become(State.TRYING)
        if (socket == null) connect() else greet()
    }

    /** The phone has lost all networks. */
    fun lost() = hand.post {
        isOffline = true
        if (code != null && !state.isFinal) again(State.NO_NET)
    }

    /** It has one again, or the one it has leads to the internet again. */
    fun found() = hand.post {
        isOffline = false
        if (socket == null) look()
    }

    /** It has another one, as after a change from Wi-Fi to mobile, and nothing more comes over the old one. */
    fun moved() = hand.post {
        isOffline = false
        beat = BEAT
        borne = 0
        enough = 1
        if (code != null && !state.isFinal) renew()
    }

    /** The alarm rang: it is time to try again, or to see whether the line still stands. */
    fun ring() = hand.post {
        if (code == null || state.isFinal) return@post
        val left = beat - (hand.now - heardAt)
        if (socket == null) connect() else if (left > SLACK) around.ringIn(left) else touch()
    }

    /** While the owner looks, a Mac that has fallen asleep is noticed within half a minute. After that the phone may fall asleep at
     * any moment, also in the middle of a try. */
    fun watch(on: Boolean) = hand.post {
        hand.forget(WATCH)
        if (on) watchOn() else if (code != null && !state.isFinal) {
            around.ringIn(if (socket == null) SOONEST else beat)
            around.stayAwake(if (talk == null && state != State.NO_MAC) TRY else SHORT)
        }
    }

    private fun watchOn(): Unit = hand.later(WATCH, LOOK) {
        if (talk == null || hand.now - heardAt >= LOOK) look()
        watchOn()
    }

    private fun look(patience: Long = PATIENCE) {
        if (code == null || state.isFinal) return
        if (socket == null) {
            pause = FIRST_PAUSE
            connect()
        } else if (talk != null) ping(patience) else if (state == State.NO_MAC) greet()
    }

    /** What goes on, as it happens: asked for whenever the Mac is there, until nobody follows it any more. */
    fun follow(name: String, path: () -> String, event: (String) -> Unit) = hand.post {
        if (name !in streams) streams[name] = Stream(path, event).also { if (talk != null) start(it) }
    }

    fun leave(name: String) = hand.post {
        val stream = streams.remove(name) ?: return@post
        if (asked.remove(stream.id) != null) tell(JSONObject().put("id", stream.id).put("cancel", true))
    }

    /** wait: so long it may take until the Mac is there. If the line breaks before the answer has come, it is asked again on the
     * next one: nothing that the phone asks for does anything twice (a message has a number of its own, "once"). */
    fun ask(method: String, path: String, body: String = "", wait: Long = 0, done: (Said) -> Unit) = hand.post {
        put(Waiting(JSONObject().put("method", method).put("path", path), body, hand.now + wait, done))
        if (talk == null && wait > 0) look()
    }

    private fun put(it: Waiting) {
        if (talk != null) {
            val all = ByteArrayOutputStream()
            val ask = Asked(all::write) { said -> if (said.status == 0) put(it) else it.done(Said(said.status, said.type, all.toByteArray())) }
            send(it.question, it.body, ask)?.let { id -> expect(id, ask) }
        } else if (it.until <= hand.now || state.isFinal || code == null) it.done(NOTHING)
        else if (waiting.add(it)) hand.later(it, it.until - hand.now) { if (waiting.remove(it)) it.done(NOTHING) }
    }

    /** Nothing will come any more for what still waits. */
    private fun giveUp() = waiting.toList().also { waiting.clear() }.forEach { hand.forget(it); it.done(NOTHING) }

    private fun send(head: JSONObject, body: String, ask: Asked): Int? {
        if (talk == null) return null
        val id = ++count
        asked[id] = ask
        tell(head.put("id", id), body)
        return id
    }

    private fun tell(head: JSONObject, body: String = "") {
        val talk = talk ?: return
        socket?.send(talk.seal(head.toString(), body.toByteArray()).toByteString())
    }

    /** An answer has to come, or at least a sign of life: a Mac that sleeps says nothing, and its line still stands for a while. */
    private fun expect(id: Int, ask: Asked): Unit = hand.later(null, QUIET) {
        if (asked[id] !== ask) return@later
        if (hand.now - heardAt >= QUIET) ping()
        expect(id, ask)
    }

    /** Asks the Mac for a sign of life. If none comes, this line may be dead without saying so, and a new one tells what it is. */
    private fun ping(patience: Long = PATIENCE) {
        if (isPinging) return
        isPinging = true
        val here = talk
        val late = Any()
        fun wait(): Unit = hand.later(late, patience) {
            // Something long may be on its way before the answer.
            if (talk === here) if (hand.now - heardAt < patience) wait() else if (state == State.UP) renew() else again(State.NO_MAC)
        }
        wait()
        send(JSONObject().put("ping", true), "", Asked({}) {
            hand.forget(late)
            if (talk === here) isPinging = false
        })
    }

    /** Lets the way to Cloudflare feel that it is still used, and sees whether it is there. The Mac does not hear of it. */
    private fun touch() {
        around.stayAwake(TOUCH + 1_000)
        around.ringIn(beat)
        socket?.send("ping")
        hand.later(TOUCHED, TOUCH) {
            doubtedAt = hand.now
            renew()
        }
    }

    /** The line has borne this silence, so the next one may be longer: each touch costs some seconds of radio. */
    private fun touched() {
        if (++borne >= enough) {
            borne = 0
            // It bears the longest one, so what broke before was something else.
            if (beat == LONGEST_BEAT) enough = 1
            beat = minOf(beat * 3 / 2, LONGEST_BEAT)
        }
        around.ringIn(beat)
        around.stayAwake(SHORT)
    }

    /** A new line stands at once where the one before was dead: somewhere on the way a line that is silent for so long is forgotten. If
     * it takes longer, the phone had no internet for a while, as in the underground, and that says nothing of the silence. */
    private fun forgotten() {
        if (doubtedAt > 0 && hand.now - doubtedAt < AT_ONCE) {
            beat = maxOf(beat / 2, SHORTEST_BEAT)
            borne = 0
            enough = minOf(enough * 16, MOST_ENOUGH)
        }
        doubtedAt = 0
    }

    private fun heard() {
        heardAt = hand.now
        hand.forget(TOUCHED)
    }

    private fun start(stream: Stream) {
        var rest = ByteArray(0)
        val here = talk
        stream.id = send(JSONObject().put("method", "GET").put("path", stream.path()), "", Asked({ piece ->
            rest += piece
            while (true) {
                val end = (0 until rest.size - 1).firstOrNull { rest[it] == LF && rest[it + 1] == LF } ?: break
                val said = String(rest, 0, end)
                rest = rest.copyOfRange(end + 2, rest.size)
                if (said.startsWith("data: ")) stream.event(said.substring(6))
            }
        }) { if (talk === here && it.status < 400) again(State.TRYING) }) ?: 0
    }

    private fun connect() {
        val code = code ?: return
        hand.forget(RETRY)
        if (state == State.OFF) become(State.TRYING)
        around.stayAwake(TRY)
        heardAt = hand.now
        val request = Request.Builder().url("https://${code.host}/phone").header("Authorization", "Bearer ${code.key}").build()
        socket = sockets.newWebSocket(request, object : WebSocketListener() {
            // Only the newest socket counts.
            fun on(ws: WebSocket, act: () -> Unit) = hand.post { if (socket === ws) act() }
            override fun onOpen(webSocket: WebSocket, response: Response) {
                on(webSocket) {
                    missedAt = 0
                    unheard = 0
                    forgotten()
                    greet()
                }
            }
            override fun onMessage(webSocket: WebSocket, text: String) {
                on(webSocket) {
                    heard()
                    when (text) {
                        "mac" -> greet()
                        "no mac" -> { hangUp(); noMac() }
                        "pong" -> touched()
                    }
                }
            }
            override fun onMessage(webSocket: WebSocket, bytes: ByteString) { on(webSocket) { take(bytes.toByteArray()) } }
            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                on(webSocket) { again(when (code) { ANOTHER -> State.OTHER; OLD_KEY -> State.CUT_OFF; else -> State.TRYING }) }
            }
            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                on(webSocket) {
                    if (response != null) unheard = 0
                    again(when (response?.code) {
                        null -> if (++unheard > 3 && leadsOut && !isOffline) State.NO_WAY else State.NO_NET
                        401 -> State.CUT_OFF
                        // Right after the Mac has made it, not all of Cloudflare knows the address yet.
                        404 -> {
                            if (missedAt == 0L) missedAt = hand.now
                            if (hand.now - missedAt >= NEW_ADDRESS) State.NO_RELAY else State.TRYING
                        }
                        else -> State.BUSY
                    })
                }
            }
        })
    }

    private fun greet() {
        hangUp()
        around.stayAwake(TRY)
        salt = ByteArray(16).also { SecureRandom().nextBytes(it) }
        val mine = salt
        val here = socket
        here?.send((byteArrayOf(HELLO) + mine).toByteString())
        // A Mac that has just fallen asleep is not gone yet for the Worker.
        hand.later(null, PATIENCE) { if (salt === mine && talk == null && socket === here) noMac() }
    }

    private fun noMac() {
        become(State.NO_MAC)
        around.ringIn(beat)
        around.stayAwake(SHORT)
    }

    private fun take(message: ByteArray) {
        val code = code ?: return
        val talk = talk
        if (message.size == 33 && message[0] == READY) {
            // An answer to an earlier greeting is out of date.
            if (talk != null || !message.copyOfRange(17, 33).contentEquals(salt)) return
            heard()
            this.talk = Sealed(code.secret, salt, message.copyOfRange(1, 17))
            // Whether it is the Mac shows by its first sealed word. What is asked already goes with that, readable only for the Mac.
            ping()
            streams.values.forEach(::start)
            waiting.toList().also { waiting.clear() }.forEach { hand.forget(it); put(it) }
        } else if (message.isNotEmpty() && message[0] == DATA && talk != null) {
            val (text, body) = try { talk.open(message) } catch (e: GeneralSecurityException) { return again(State.TRYING) }
            heard()
            // Time enough to tell the owner what came.
            around.stayAwake(TELL)
            if (state != State.UP) {
                pause = FIRST_PAUSE
                talks++
                become(State.UP)
                around.ringIn(beat)
            }
            val head = JSONObject(text)
            if (head.has("app")) around.brings(head.getLong("app"))
            val ask = asked[head.getInt("id")] ?: return
            if (head.has("status")) {
                ask.status = head.getInt("status")
                ask.type = head.optString("type")
            }
            if (body.isNotEmpty()) ask.heard(if (head.optBoolean("packed")) InflaterInputStream(body.inputStream()).readBytes() else body)
            if (head.optBoolean("end")) asked.remove(head.getInt("id"))?.run { done(Said(status, type, ByteArray(0))) }
        }
    }

    /** The conversation is over: nobody answers what is still asked. */
    private fun hangUp() {
        talk = null
        isPinging = false
        if (state == State.UP) become(State.TRYING)
        val left = asked.values.toList()
        asked.clear()
        left.forEach { it.done(NOTHING) }
    }

    private fun drop() {
        val old = socket
        socket = null
        hand.forget(RETRY)
        hand.forget(TOUCHED)
        old?.cancel()
        hangUp()
    }

    /** A new line at once, in place of one that may be dead. */
    private fun renew() {
        drop()
        pause = FIRST_PAUSE
        connect()
    }

    private fun again(why: State) {
        drop()
        become(why)
        // Trying on by itself, two phones with the same code would push each other out for ever.
        if (why.isFinal) {
            giveUp()
            around.ringIn(null)
            return around.stayAwake(0)
        }
        // Without any network it waits for one. The alarm is there in case Android does not tell of it.
        val wait = if (isOffline) VERY_LONG else pause
        hand.later(RETRY, wait) { if (socket == null) connect() }
        // No alarm rings sooner than after some seconds: for so long the phone stays awake.
        if (wait < SOONEST) around.stayAwake(wait + 1_000) else {
            around.ringIn(wait)
            around.stayAwake(SHORT)
        }
        pause = minOf(pause * 2, if (why == State.NO_RELAY) VERY_LONG else LONGEST_PAUSE)
    }

    private fun become(new: State) {
        if (state == new) return
        state = new
        around.changed(new)
    }

    companion object {
        /** So long the Mac may say nothing while something is asked, and then so long to a question whether it is there. */
        const val QUIET = 7_000L
        const val PATIENCE = 5_000L
        /** For the owner who has just opened the app. */
        const val QUICK = 2_500L
        const val LOOK = 30_000L
        const val FIRST_PAUSE = 1_000L
        const val LONGEST_PAUSE = 240_000L
        const val VERY_LONG = 900_000L
        /** After so long without a word the phone touches the line, or the networks on the way might forget it: some do after five
         * minutes, others after half an hour. What this one bears shows with time. And so long the answer may take. */
        const val BEAT = 270_000L
        const val SHORTEST_BEAT = 60_000L
        const val LONGEST_BEAT = 840_000L
        const val AT_ONCE = 5_000L
        const val MOST_ENOUGH = 256
        const val NEW_ADDRESS = 300_000L
        const val SLACK = 15_000L
        const val TOUCH = 10_000L
        /** So long the phone stays awake at most: until it is connected, to tell what came, and to finish. */
        const val TRY = 25_000L
        const val TELL = 3_000L
        const val SHORT = 500L
        /** Android rings no alarm sooner than this. */
        const val SOONEST = 5_000L
        private const val LF = '\n'.code.toByte()
        /** Why the Worker closes a line (relay.js). */
        const val ANOTHER = 4000
        const val OLD_KEY = 4001
        private val RETRY = Any()
        private val WATCH = Any()
        private val TOUCHED = Any()
        private val NOTHING = Said(0, "", ByteArray(0))
    }
}
