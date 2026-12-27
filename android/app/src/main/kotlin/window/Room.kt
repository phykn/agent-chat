package chat.agent.phone

import android.view.View
import androidx.core.graphics.Insets
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsAnimationCompat
import androidx.core.view.WindowInsetsCompat

/**
 * Keeps the window clear of the strips and the keyboard of the phone. The page moves along with the keyboard by itself (onMove, with
 * how long that takes). It gets its new size after the keyboard has come, and before it goes.
 */
class Room(all: View, onMove: (within: Long) -> Unit) {
    /** How high the keyboard is. */
    var keys = 0
        private set

    init {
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
                onMove(within)
            }
            if (within == 0L || !comes) makeRoom()
            WindowInsetsCompat.CONSUMED
        }
    }
}
