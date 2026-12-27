package chat.agent.phone

import android.app.ForegroundServiceStartNotAllowedException
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import androidx.core.app.ServiceCompat

/** Keeps the app alive while its window is closed, so that messages come. Android shows a quiet notification for it. */
class LineService : Service() {
    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        isRunning = true
        val app = application as App
        val type = if (Build.VERSION.SDK_INT >= 34) ServiceInfo.FOREGROUND_SERVICE_TYPE_REMOTE_MESSAGING else 0
        ServiceCompat.startForeground(this, 1, app.news.standing(), type)
        // Android has started it again after it had ended the app.
        if (intent == null) app.connect()
        return START_STICKY
    }

    override fun onDestroy() {
        isRunning = false
    }

    companion object {
        private var isRunning = false

        fun start(context: Context) {
            if (isRunning) return
            try {
                context.startForegroundService(Intent(context, LineService::class.java))
            } catch (e: IllegalStateException) {
                // Not allowed from the background; the next opening of the window starts it.
                if (Build.VERSION.SDK_INT < 31 || e !is ForegroundServiceStartNotAllowedException) throw e
            }
        }

        fun stop(context: Context) {
            context.stopService(Intent(context, LineService::class.java))
        }
    }
}
