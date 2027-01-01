package chat.agent.phone

import android.app.Activity
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer

/**
 * Turns what the owner says into text while they speak. The phone does that by itself: the sound never leaves it. Android ends at each
 * pause, so this begins anew until the owner stops it or says nothing more.
 *
 * loud: the same number, and how loud the owner speaks, from 0 to 1.
 * tell: the number that the page gave, all the text so far, and how it stands ("on", "" when it is over, or why it does not work).
 */
class Listening(private val window: Activity, private val loud: (Int, Float) -> Unit, private val tell: (Int, String, String) -> Unit) {
    private val main = Handler(Looper.getMainLooper())
    private var recognizer: SpeechRecognizer? = null
    private var id = 0
    private var language = ""
    private var said = "" // what does not change any more
    private var now = "" // and what still does
    private var empty = 0 // how often in a row nothing was heard
    private var isOpen = false // Android hears, or still writes down what it has heard
    private var isEnding = false
    private var loudAt = 0L

    private val text get() = listOf(said, now).filter { it.isNotEmpty() }.joinToString(" ")

    fun start(id: Int, language: String) {
        end()
        if (Build.VERSION.SDK_INT < 31 || !SpeechRecognizer.isOnDeviceRecognitionAvailable(window)) return refuse(id, "language")
        this.id = id
        this.language = language
        said = ""
        now = ""
        empty = 0
        isEnding = false
        recognizer = SpeechRecognizer.createOnDeviceSpeechRecognizer(window).also { it.setRecognitionListener(Heard(it)) }
        listen()
    }

    fun refuse(id: Int, why: String) = tell(id, "", why)

    private fun request() = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
        .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
        .putExtra(RecognizerIntent.EXTRA_LANGUAGE, language)
        .putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)

    private fun listen() {
        isOpen = true
        recognizer?.startListening(request())
    }

    /** The owner has said all. Who presses the button is often still at the last syllable, so this hears on for a moment. The last words
     * come after that. */
    fun stop() {
        val mine = recognizer ?: return
        if (isEnding) return
        isEnding = true
        if (!isOpen) return end()
        main.postDelayed({
            if (recognizer === mine) mine.stopListening()
        }, LAST_SYLLABLE)
        main.postDelayed({ if (recognizer === mine) end() }, LAST_WORDS)
    }

    fun end(how: String = "") {
        val mine = recognizer ?: return
        recognizer = null
        mine.destroy()
        tell(id, text, how)
    }

    /** A part is over: what was heard stays, and the next one begins. */
    private fun next(heard: String) {
        isOpen = false
        now = heard
        said = text
        now = ""
        empty = if (heard.isEmpty()) empty + 1 else 0
        if (isEnding || empty >= MOST_EMPTY) return end()
        tell(id, text, "on")
        val mine = recognizer
        main.postDelayed({ if (recognizer === mine && !isEnding) listen() }, A_BREATH)
    }

    private fun download() {
        if (Build.VERSION.SDK_INT >= 33) recognizer?.triggerModelDownload(request())
        end(if (Build.VERSION.SDK_INT >= 33) "model" else "language")
    }

    private inner class Heard(private val from: SpeechRecognizer) : RecognitionListener {
        private fun words(results: Bundle?) = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()?.trim().orEmpty()

        override fun onReadyForSpeech(params: Bundle?) { if (recognizer === from && !isEnding) tell(id, text, "on") }

        override fun onPartialResults(results: Bundle?) {
            val heard = words(results)
            if (recognizer !== from || heard.isEmpty()) return
            now = heard
            tell(id, text, "on")
        }

        override fun onResults(results: Bundle?) { if (recognizer === from) next(words(results).ifEmpty { now }) }

        override fun onError(error: Int) {
            if (recognizer !== from) return
            when (error) {
                SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> end("denied")
                SpeechRecognizer.ERROR_LANGUAGE_NOT_SUPPORTED -> end("language")
                SpeechRecognizer.ERROR_LANGUAGE_UNAVAILABLE -> download()
                // What was heard before a pause without an end stays too.
                SpeechRecognizer.ERROR_NO_MATCH, SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> next(now)
                else -> end(if (isEnding || text.isNotEmpty()) "" else "failed")
            }
        }

        override fun onBeginningOfSpeech() {}
        /** Android tells it in a decibel of its own: about -2 is silence, and 10 is loud. */
        override fun onRmsChanged(decibels: Float) {
            val at = SystemClock.uptimeMillis()
            if (recognizer !== from || at - loudAt < BETWEEN) return
            loudAt = at
            loud(id, ((decibels + 2) / 12).coerceIn(0f, 1f))
        }

        override fun onBufferReceived(sound: ByteArray?) {}
        override fun onEndOfSpeech() {}
        override fun onEvent(type: Int, params: Bundle?) {}
    }

    private companion object {
        const val MOST_EMPTY = 2
        const val A_BREATH = 50L
        const val BETWEEN = 25L
        const val LAST_SYLLABLE = 500L
        const val LAST_WORDS = 3_500L
    }
}
