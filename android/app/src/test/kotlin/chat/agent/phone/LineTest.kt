package chat.agent.phone

import okhttp3.Protocol
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import okio.ByteString.Companion.toByteString
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.IOException
import java.nio.ByteBuffer
import java.util.zip.DeflaterOutputStream
import javax.crypto.Cipher
import javax.crypto.spec.GCMParameterSpec
import kotlin.random.Random

private const val SECOND = 1_000L
private const val MINUTE = 60 * SECOND
private const val HOUR = 60 * MINUTE

/** What the connection does in the pocket, by a clock that runs through a day in a moment. */
class LineTest {
    private val world = World()
    private val line = world.line
    private val news = ArrayList<String>()

    private fun begin(isOpen: Boolean = false) {
        world.isOpen = isOpen
        line.follow("news", { "/api/news" }) { news += it }
        line.open(CODE)
        world.run(5 * SECOND)
    }

    @Test
    fun asksAndHears() {
        begin()
        assertEquals(State.UP, line.state)
        world.mac.says["/page"] = "a long text ".repeat(100)
        val got = ArrayList<Said>()
        line.ask("GET", "/page") { got += it }
        line.ask("GET", "/nothing") { got += it }
        world.run(SECOND)
        assertEquals(listOf(200, 404), got.map { it.status })
        assertEquals("a long text ".repeat(100), String(got[0].body))
        world.mac.tell("hello")
        world.run(SECOND)
        assertEquals(listOf("hello"), news)
    }

    @Test
    fun everyLineSaysWhichAppTheMacHas() {
        world.mac.brings = 301
        begin()
        assertEquals(listOf(301L), world.brought)
        // The Mac has changed its version, and its line is a new one.
        world.mac.brings = 302
        world.close(1001)
        world.run(5 * SECOND)
        assertEquals(302L, world.brought.last())
        // One that was built without the phone's app says nothing of it.
        world.mac.brings = 0
        world.close(1001)
        world.run(5 * SECOND)
        assertEquals(State.UP, line.state)
        assertEquals(302L, world.brought.last())
    }

    @Test
    fun theMacHearsThatTheOwnerHasDisconnectedThisPhone() {
        begin()
        // Closed only because nothing is to be told: the code stays valid here.
        line.close()
        world.run(SECOND)
        assertFalse(world.mac.isLeft)
        begin()
        line.close(isForGood = true)
        world.run(SECOND)
        assertTrue(world.mac.isLeft)
        assertEquals(State.OFF, line.state)
        // Without a line there is nobody to tell.
        world.mac.isThere = false
        begin()
        line.close(isForGood = true)
        world.run(SECOND)
        assertEquals(State.OFF, line.state)
    }

    @Test
    fun aQuietDayCostsNearlyNothing() {
        begin()
        world.reset()
        world.run(24 * HOUR)
        assertEquals(State.UP, line.state)
        // Once in 14 minutes, some tenths of a second each.
        assertTrue("${world.wakes} wakes", world.wakes in 100..115)
        assertTrue("${world.awake} ms", world.awake < 90 * SECOND)
        assertEquals(0, world.sockets)
        println("a quiet day: ${world.wakes} wakes, ${world.awake / 1000} s awake")
        world.mac.tell("still there")
        world.run(SECOND)
        assertEquals(listOf("still there"), news)
    }

    @Test
    fun aNetworkThatForgetsIsLearnt() {
        for (memory in listOf(2, 5, 8, 13)) {
            val world = World()
            val news = ArrayList<Long>()
            world.forgets = memory * MINUTE
            world.line.follow("news", { "/api/news" }) { news += world.now - it.toLong() }
            world.line.open(CODE)
            world.run(24 * HOUR)
            // It fell asleep on a few lines, and then no more.
            assertTrue("$memory min: ${world.sockets} lines", world.sockets <= 4)
            val before = world.sockets
            repeat(50) {
                world.run(Random(it).nextLong(HOUR))
                world.mac.tell("${world.now}")
            }
            world.run(HOUR)
            // Once in a day or two it tries whether the network bears more by now.
            assertTrue("$memory min: ${world.sockets - before} lines", world.sockets - before <= 4)
            assertTrue("$memory min: ${news.size} came", news.size >= 46 && news.all { it < SECOND })
        }
    }

    /** As when the internet stops for a moment now and then: that says nothing of how long this network bears silence. */
    @Test
    fun linesThatBreakNowAndThenDoNotWakeThePhoneMoreForGood() {
        begin()
        repeat(4) {
            world.run(26 * HOUR)
            world.mute()
        }
        world.run(5 * 24 * HOUR)
        world.reset()
        world.run(24 * HOUR)
        assertTrue("${world.wakes} wakes", world.wakes in 100..115)
        // All of it at once is over after some days, too.
        repeat(4) {
            world.mute()
            world.run(HOUR)
        }
        world.run(7 * 24 * HOUR)
        world.reset()
        world.run(24 * HOUR)
        assertTrue("${world.wakes} wakes", world.wakes in 100..150)
    }

    @Test
    fun aTunnelSaysNothingOfTheNetwork() {
        begin()
        world.run(6 * HOUR)
        repeat(6) {
            world.isThere = false
            world.mute()
            world.run(20 * MINUTE)
            world.isThere = true
            world.run(HOUR)
        }
        assertEquals(State.UP, line.state)
        world.reset()
        world.run(24 * HOUR)
        assertTrue("${world.wakes} wakes", world.wakes in 100..115)
    }

    @Test
    fun aNetworkThatLetsNobodyThroughIsNamed() {
        world.isThere = false
        line.leadsOut = true
        begin()
        assertEquals(State.NO_NET, line.state)
        world.run(MINUTE)
        assertEquals(State.NO_WAY, line.state)
        world.isThere = true
        world.run(5 * MINUTE)
        assertEquals(State.UP, line.state)
    }

    @Test
    fun anotherNetworkBeginsAnew() {
        begin()
        world.forgets = 3 * MINUTE
        world.run(3 * HOUR)
        world.forgets = 24 * HOUR
        world.reset()
        world.run(2 * HOUR)
        val careful = world.wakes
        line.moved()
        world.run(HOUR)
        world.reset()
        world.run(2 * HOUR)
        assertTrue("$careful, then ${world.wakes}", world.wakes < careful / 4)
    }

    @Test
    fun withoutANetworkItWaitsForOne() {
        begin()
        world.isThere = false
        line.lost()
        world.run(SECOND)
        assertEquals(State.NO_NET, line.state)
        world.reset()
        world.run(8 * HOUR)
        // Now and then it looks by itself, in case nobody tells it.
        assertTrue("${world.sockets} tries", world.sockets in 25..35)
        assertTrue("${world.awake} ms", world.awake < 60 * SECOND)
        world.mac.tell("one")
        world.isThere = true
        line.found()
        world.run(2 * SECOND)
        assertEquals(State.UP, line.state)
    }

    @Test
    fun aNetworkThatNobodyReportsIsFoundToo() {
        begin()
        world.isThere = false
        world.mute()
        world.run(HOUR)
        assertEquals(State.NO_NET, line.state)
        world.isThere = true
        world.run(5 * MINUTE)
        assertEquals(State.UP, line.state)
    }

    @Test
    fun aMacThatGoesAndComes() {
        begin()
        world.mac.isThere = false
        world.hear("no mac")
        world.run(SECOND)
        assertEquals(State.NO_MAC, line.state)
        world.reset()
        world.run(24 * HOUR)
        assertEquals(State.NO_MAC, line.state)
        assertTrue("${world.awake} ms", world.awake < 90 * SECOND)
        world.mac.isThere = true
        world.hear("mac")
        world.run(SECOND)
        assertEquals(State.UP, line.state)
        world.mac.tell("back")
        world.run(SECOND)
        assertEquals(listOf("back"), news)
    }

    @Test
    fun ofTwoGreetingsTheLastCounts() {
        begin()
        world.reset()
        world.hear("mac")
        world.hear("mac")
        world.run(SECOND)
        assertEquals(State.UP, line.state)
        world.mac.tell("hello")
        world.run(MINUTE)
        assertEquals(listOf("hello"), news)
        assertEquals(0, world.sockets)
    }

    @Test
    fun aMacThatFallsAsleepIsNoticedWhileTheOwnerLooks() {
        begin(isOpen = true)
        line.watch(true)
        world.run(10 * MINUTE)
        assertEquals(1, world.sockets)
        world.mac.isAsleep = true
        world.run(45 * SECOND)
        assertEquals(State.NO_MAC, line.state)
        world.mac.isAsleep = false
        world.run(31 * SECOND)
        assertEquals(State.UP, line.state)
    }

    @Test
    fun cloudflareInTrouble() {
        begin()
        world.status = 503
        world.mute()
        world.reset()
        world.run(24 * HOUR)
        assertEquals(State.BUSY, line.state)
        assertTrue("${world.sockets} tries", world.sockets in 300..380)
        world.status = 101
        world.run(5 * MINUTE)
        assertEquals(State.UP, line.state)
    }

    @Test
    fun theOwnerDoesNotWaitForADeadLine() {
        begin()
        // The network has forgotten the line without a word.
        world.mute()
        world.run(MINUTE)
        world.isOpen = true
        line.check()
        val at = world.now
        val got = ArrayList<Pair<Long, Said>>()
        world.mac.says["/api/chat"] = "sent"
        line.ask("POST", "/api/chat", "hello", 8 * SECOND) { got += world.now - at to it }
        world.run(10 * SECOND)
        assertEquals(listOf(200), got.map { it.second.status })
        assertTrue("${got[0].first} ms", got[0].first < 4 * SECOND)
        assertEquals(listOf("hello"), world.mac.got)
        // None that would answer: it says so when the time is over, and not later.
        world.mac.isThere = false
        world.hear("no mac")
        line.ask("GET", "/api/chat", "", 8 * SECOND) { got += world.now to it }
        world.run(7 * SECOND)
        assertEquals(1, got.size)
        world.run(2 * SECOND)
        assertEquals(0, got[1].second.status)
    }

    @Test
    fun closedInTheMiddleOfATryItGoesOn() {
        for (moment in 0L..3_000L step 100) {
            val world = World()
            world.isOpen = true
            world.line.follow("news", { "/api/news" }) { }
            world.line.open(CODE)
            world.line.watch(true)
            world.isThere = false
            world.run(moment)
            world.isOpen = false
            world.line.watch(false)
            world.run(20 * SECOND)
            world.isThere = true
            world.run(MINUTE)
            assertEquals("closed after $moment ms", State.UP, world.line.state)
        }
    }

    @Test
    fun cutOffIsTheEnd() {
        for ((close, state) in listOf(4000 to State.OTHER, 4001 to State.CUT_OFF)) {
            val world = World()
            world.line.open(CODE)
            world.run(5 * SECOND)
            world.close(close)
            world.run(SECOND)
            assertEquals(state, world.line.state)
            world.reset()
            world.line.found()
            world.line.moved()
            world.line.check()
            world.run(24 * HOUR)
            assertEquals(0, world.sockets)
            assertEquals(0, world.wakes)
        }
        begin()
        world.close(4000)
        world.run(SECOND)
        line.tryAgain()
        world.run(2 * SECOND)
        assertEquals(State.UP, line.state)
        world.status = 401
        world.mute()
        world.run(HOUR)
        assertEquals(State.CUT_OFF, line.state)
    }

    @Test
    fun aNewAddressMayTakeAMoment() {
        world.status = 404
        begin()
        assertEquals(State.TRYING, line.state)
        world.run(4 * MINUTE)
        assertEquals(State.TRYING, line.state)
        world.status = 101
        world.run(5 * MINUTE)
        assertEquals(State.UP, line.state)
        world.status = 404
        world.mute()
        world.run(HOUR)
        assertEquals(State.NO_RELAY, line.state)
        world.reset()
        world.run(24 * HOUR)
        assertTrue("${world.sockets} tries", world.sockets in 90..100)
    }

    @Test
    fun whatNobodyFollowsAnyMoreIsNotSent() {
        begin()
        val events = ArrayList<String>()
        line.follow("events", { "/api/events" }) { events += it }
        world.run(SECOND)
        assertEquals(setOf("/api/news", "/api/events"), world.mac.streams.values.toSet())
        line.leave("events")
        world.run(SECOND)
        assertEquals(setOf("/api/news"), world.mac.streams.values.toSet())
        // Nor on the next line.
        world.hear("mac")
        world.run(SECOND)
        assertEquals(listOf("/api/news"), world.mac.streams.values.toList())
    }

    @Test
    fun nothingWaitsForTheNextCode() {
        begin()
        world.mac.isThere = false
        world.hear("no mac")
        val got = ArrayList<Said>()
        line.ask("POST", "/api/chat", "for this Mac", 8 * SECOND) { got += it }
        world.run(SECOND)
        line.close()
        world.run(100)
        assertEquals(listOf(0), got.map { it.status })
        world.mac.isThere = true
        line.open(CODE)
        world.run(5 * SECOND)
        assertEquals(State.UP, line.state)
        assertEquals(emptyList<String>(), world.mac.got)
        assertFalse(world.mac.got.any())
    }

    private companion object {
        val SECRET = "A".repeat(43)
        val CODE = Code.from("agentchat:1:agent-chat.me.workers.dev:${"k".repeat(43)}:$SECRET")!!
    }

    /** A phone that sleeps unless something keeps it awake, the way to Cloudflare, and a Mac behind it. */
    private class World : Hand, Around, WebSocket.Factory {
        val line = Line(this, this, this)
        val mac = Mac()
        /** The screen is on. */
        var isOpen = false
        /** The network: whether it is there, what Cloudflare says, and after how much silence a line is forgotten. */
        var isThere = true
        var status = 101
        var forgets = 24 * HOUR * 365

        /** What it has cost since the last reset. */
        var wakes = 0
        var awake = 0L
        var sockets = 0
        fun reset() { wakes = 0; awake = 0; sockets = 0 }

        override var now = 0L
        private var uptime = 0L
        private var keptUntil = 0L
        private var arrivedAt = -SECOND
        private var alarm: Long? = null
        private var socket: Socket? = null
        private val posts = ArrayDeque<() -> Unit>()
        private class Due(val at: Long, val what: Any?, val act: () -> Unit)
        private val timers = ArrayList<Due>()
        private val arrivals = ArrayList<Due>()

        override fun post(act: () -> Unit) { posts += act }
        override fun later(what: Any?, wait: Long, act: () -> Unit) { timers += Due(uptime + wait, what, act) }
        override fun forget(what: Any) { timers.removeAll { it.what === what } }
        override fun changed(state: State) {}
        override fun ringIn(wait: Long?) { alarm = wait?.let { now + it } }
        val brought = ArrayList<Long>()
        override fun brings(version: Long) { brought += version }
        override fun stayAwake(wait: Long) { keptUntil = if (isOpen) 0 else now + wait }
        private fun arrives(wait: Long, act: () -> Unit) { arrivals += Due(now + wait, null, act) }

        fun run(time: Long) {
            val end = now + time
            while (true) {
                while (posts.isNotEmpty()) posts.removeFirst()()
                // For what comes from outside the phone itself stays awake for a moment.
                val until = if (isOpen) Long.MAX_VALUE else maxOf(keptUntil, arrivedAt + 50)
                val isAwake = now < until
                val timer = if (isAwake) timers.minByOrNull { it.at } else null
                val arrival = arrivals.minByOrNull { it.at }
                val next = listOfNotNull(timer?.let { now + maxOf(0, it.at - uptime) }, arrival?.at, alarm, until.takeIf { isAwake }, end).min()
                if (isAwake) {
                    uptime += next - now
                    if (!isOpen) awake += next - now
                }
                now = next
                when {
                    timer != null && timer.at <= uptime -> { timers.remove(timer); timer.act() }
                    arrival != null && arrival.at <= now -> { arrivals.remove(arrival); wake(isAwake); arrival.act() }
                    alarm?.let { it <= now } == true -> { alarm = null; wake(isAwake); line.ring() }
                    now == end -> return
                }
            }
        }

        private fun wake(isAwake: Boolean) {
            if (!isAwake) wakes++
            arrivedAt = now
        }

        /** The Worker says something. */
        fun hear(text: String) { val here = socket!!; arrives(50) { here.hears { onMessage(here, text) } } }
        fun close(code: Int) { val here = socket!!; arrives(50) { here.hears { onClosing(here, code, "") } } }
        /** From now on nothing passes on the line that stands. */
        fun mute() { socket!!.isDead = true }

        override fun newWebSocket(request: Request, listener: WebSocketListener): WebSocket {
            sockets++
            return Socket(request, listener).also { ws ->
                socket = ws
                val answer = status
                if (!isThere) arrives(20) { ws.hears { onFailure(ws, IOException("no network"), null) } }
                else arrives(200) {
                    val said = Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(answer).message("").build()
                    ws.hears { if (answer == 101) onOpen(ws, said) else onFailure(ws, IOException("refused"), said) }
                }
            }
        }

        inner class Socket(private val request: Request, private val listener: WebSocketListener) : WebSocket {
            var isDead = false
            private var usedAt = now

            fun hears(act: WebSocketListener.() -> Unit) { if (passes()) listener.act() }
            private fun passes(): Boolean {
                if (now - usedAt > forgets) isDead = true
                usedAt = now
                return !isDead
            }
            override fun send(text: String): Boolean {
                if (passes() && text == "ping") arrives(80) { hears { onMessage(this@Socket, "pong") } }
                return true
            }
            override fun send(bytes: ByteString): Boolean {
                if (!passes()) return true
                if (!mac.isThere) arrives(50) { hears { onMessage(this@Socket, "no mac") } }
                else if (!mac.isAsleep) mac.take(bytes.toByteArray()) { said -> arrives(100) { hears { onMessage(this@Socket, said.toByteString()) } } }
                return true
            }
            override fun cancel() { isDead = true }
            override fun close(code: Int, reason: String?) = true.also { isDead = true }
            override fun queueSize() = 0L
            override fun request() = request
        }
    }

    /** The other half of Sealed, and a hub that answers what the test has laid out for it. */
    private class Mac {
        var isThere = true
        /** Its line stands, and it says nothing. */
        var isAsleep = false
        /** The phone has said goodbye. */
        var isLeft = false
        /** The app that it has for the phone. */
        var brings = 0L
        val says = HashMap<String, String>()
        /** The bodies of all that was sent to it. */
        val got = ArrayList<String>()
        val streams = LinkedHashMap<Int, String>()
        private var keys: Pair<java.security.Key, java.security.Key>? = null
        private var sent = 0L
        private var heard = 0L
        private var greetings = 0
        private var out: (ByteArray) -> Unit = {}

        fun tell(text: String) = streams.filterValues { it == "/api/news" }.keys.forEach { say(JSONObject().put("id", it), "data: $text\n\n".toByteArray()) }

        fun take(message: ByteArray, answer: (ByteArray) -> Unit) {
            out = answer
            if (message[0] == HELLO) {
                val salt = ByteArray(16) { greetings.toByte() }.also { greetings++ }
                val both = message.copyOfRange(1, 17) + salt
                keys = Sealed.key(CODE.secret, both, "agent-chat phone") to Sealed.key(CODE.secret, both, "agent-chat mac")
                sent = 0
                heard = 0
                streams.clear()
                return out(byteArrayOf(READY) + salt + message.copyOfRange(1, 17))
            }
            val plain = ByteBuffer.wrap(cipher(Cipher.DECRYPT_MODE, keys!!.first, ++heard).doFinal(message, 1, message.size - 1))
            val head = JSONObject(String(ByteArray(plain.getInt()).also { plain.get(it) }))
            val body = String(ByteArray(plain.remaining()).also { plain.get(it) })
            val id = head.getInt("id")
            fun reply() = JSONObject().put("id", id)
            if (head.has("cancel")) { streams.remove(id); return }
            if (head.has("bye")) { isLeft = true; return }
            if (head.has("ping")) return say(reply().put("end", true).apply { if (brings > 0) put("app", brings) })
            if (body.isNotEmpty()) got += body
            val path = head.getString("path")
            if (path in listOf("/api/news", "/api/events")) {
                streams[id] = path
                return say(reply().put("status", 200).put("type", "text/event-stream"))
            }
            say(reply().put("status", if (path in says) 200 else 404).put("type", "text/plain"))
            says[path]?.let { text ->
                val packed = java.io.ByteArrayOutputStream().also { all -> DeflaterOutputStream(all).use { it.write(text.toByteArray()) } }.toByteArray()
                say(reply().put("packed", true), packed)
            }
            say(reply().put("end", true))
        }

        private fun say(head: JSONObject, body: ByteArray = ByteArray(0)) {
            val plain = head.toString().toByteArray()
            val all = ByteBuffer.allocate(4 + plain.size + body.size).putInt(plain.size).put(plain).put(body).array()
            out(byteArrayOf(DATA) + cipher(Cipher.ENCRYPT_MODE, keys!!.second, ++sent).doFinal(all))
        }

        private fun cipher(mode: Int, key: java.security.Key, count: Long) = Cipher.getInstance("AES/GCM/NoPadding").apply {
            init(mode, key, GCMParameterSpec(128, ByteBuffer.allocate(12).putInt(0).putLong(count).array()))
        }
    }
}
