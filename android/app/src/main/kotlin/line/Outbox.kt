package chat.agent.phone

import android.os.Handler
import android.os.Looper
import org.json.JSONArray
import org.json.JSONObject

/**
 * What the owner has written and the Mac does not have yet. An open page sees to that itself. A closed one hands it over, and here it
 * goes out as soon as there is a line again; so does an answer in a notification. It lies sealed on the shelf, also while the phone is
 * switched off. A message is as the page writes it: text, reply_to, once (its number, by which the Mac takes it only once), open
 * (whether the question that it answers was still open then), and refused: why the Mac did not want it. Only the main thread comes here.
 */
class Outbox(private val app: App) {
    private val main = Handler(Looper.getMainLooper())
    private val all by lazy { LinkedHashMap<String, JSONObject>().also { all -> read(app.shelf.unsent).forEach { all[it.number] = it } } }
    private val onTheWay = HashSet<String>()
    /** The numbers of those that went out since the page was told. */
    private val gone = JSONArray()

    /** Whether something is to go out as soon as there is a line. */
    val waits get() = all.values.any { !it.isRefused }

    fun find(once: String) = all[once]

    /** It did not go out. isKnown: the owner has seen that already. */
    fun keep(one: JSONObject, isKnown: Boolean) {
        put(one)
        if (app.window?.catchUp() == true) return
        app.news.unsent(one, isLoud = !isKnown)
        app.connect()
        if (app.line.state == State.UP) sendAll()
    }

    /** What still waits in the page, which closes. */
    fun takeBack(left: JSONArray) = read(left.toString()).forEach { keep(it, isKnown = true) }

    fun sendAll() = all.values.filter { !it.isRefused }.forEach { one -> send(one, isLate = true, wait = 0) { if (it) app.news.cancel(one) } }

    /** isLate: by itself, so not to a question that is settled by now. */
    fun send(one: JSONObject, isLate: Boolean, wait: Long, done: (Boolean) -> Unit) {
        if (!onTheWay.add(one.number)) return
        one.remove("refused")
        put(one)
        app.connect()
        app.line.ask("POST", "/api/chat", JSONObject(one.toString()).put("late", isLate && one.optBoolean("open", true)).toString(), wait) { said ->
            main.post {
                onTheWay -= one.number
                // The phone may have been cut off meanwhile.
                if (one.number in all) sent(one, said)
                done(said.status == 200)
            }
        }
    }

    private fun sent(one: JSONObject, said: Said) {
        if (said.status == 200) {
            all -= one.number
            gone.put(one.number)
        } else if (said.status in 400..499) one.put("refused", try { JSONObject(String(said.body)).getString("error") } catch (e: org.json.JSONException) { "" })
        store()
        if (said.status != 200 && app.window?.catchUp() != true && one.isRefused) app.news.unsent(one, isLoud = true)
        app.settle()
    }

    /** The page is there again and takes over: what is left, and the numbers of what went out. What is on its way right now comes there
     * by itself, or else a moment later. Null if there is nothing to tell. */
    fun handOver(): Pair<JSONArray, JSONArray>? {
        val left = all.values.filter { it.number !in onTheWay }
        if (left.isEmpty() && gone.length() == 0) return null
        val told = JSONArray(left) to JSONArray(gone.toString())
        left.forEach { all -= it.number; app.news.cancel(it) }
        while (gone.length() > 0) gone.remove(0)
        store()
        return told
    }

    /** The phone was cut off. */
    fun clear() = all.clear()

    private fun put(one: JSONObject) {
        all[one.number] = one
        store()
    }

    private fun store() { app.shelf.unsent = if (all.isEmpty()) null else JSONArray(all.values).toString() }

    private fun read(text: String?) = JSONArray(text ?: "[]").let { list -> List(list.length()) { list.getJSONObject(it) } }

    companion object {
        val JSONObject.number: String get() = getString("once")
        val JSONObject.isRefused get() = has("refused")
    }
}
