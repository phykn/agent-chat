package chat.agent.phone

import android.content.Context
import android.content.res.ColorStateList
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.view.Gravity
import android.view.View
import android.widget.Button
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView

/** What stands over the page when that cannot say it: a picture, a sentence or two, and what the owner can do. */
class Cover(context: Context) : ScrollView(context) {
    private val density = resources.displayMetrics.density
    private fun dp(size: Int) = (size * density).toInt()

    private val ring = ImageView(context)
    private val title = TextView(context).apply { gravity = Gravity.CENTER; setPadding(0, dp(20), 0, 0) }
    private val text = TextView(context).apply { alpha = .7f; gravity = Gravity.CENTER; setPadding(0, dp(10), 0, 0) }
    val first = Button(context).apply {
        stateListAnimator = null
        minWidth = dp(200)
        minHeight = dp(52)
    }
    val second = Button(context, null, android.R.attr.borderlessButtonStyle).apply { alpha = .7f }
    private val middle = LinearLayout(context).apply {
        orientation = LinearLayout.VERTICAL
        gravity = Gravity.CENTER
        setPadding(dp(32), dp(16), dp(32), dp(16))
        addView(ring, LinearLayout.LayoutParams(dp(88), dp(88)))
        addView(title)
        addView(text)
        addView(first, LinearLayout.LayoutParams(-2, -2).apply { topMargin = dp(24) })
        addView(second)
    }

    init {
        // Large text on a phone that lies has to be scrolled.
        isFillViewport = true
        addView(middle)
    }

    var isEmpty = false
        set(value) {
            field = value
            middle.visibility = if (value) View.INVISIBLE else View.VISIBLE
        }

    fun paint(paper: Int, ink: Int) {
        setBackgroundColor(paper)
        ring.setImageResource(R.drawable.ring)
        for (words in listOf(title, text, second)) words.setTextColor(ink)
        for ((words, size) in listOf(title to 22f, text to 15f, first to 15f, second to 15f)) words.textSize = size
        first.setTextColor(paper)
        first.background = RippleDrawable(ColorStateList.valueOf(0x44888888), GradientDrawable().apply { cornerRadius = 26 * resources.displayMetrics.density; setColor(ink) }, null)
    }

    fun says(what: Int, more: Int?) {
        title.says(what)
        text.says(more ?: what)
        text.visibility = if (more == null) View.GONE else View.VISIBLE
    }

    /** Read aloud, it goes without the joiners (whole). */
    private fun TextView.says(id: Int) {
        text = context.whole(id)
        contentDescription = context.getString(id)
    }
}

/** What a button of the cover says and does; without a word it is not there. */
fun Button.does(word: Int?, act: () -> Unit) {
    visibility = if (word == null) View.GONE else View.VISIBLE
    word?.let(::setText)
    setOnClickListener { act() }
}

/** Words stay whole at the end of a line, in Korean too: a joiner stands between their letters. */
fun Context.whole(id: Int) = getString(id).replace(Regex("(?<=[가-힣])(?=[가-힣.,])"), "\u2060")
