package chat.agent.phone

import android.app.PendingIntent
import android.app.job.JobInfo
import android.app.job.JobParameters
import android.app.job.JobScheduler
import android.app.job.JobService
import android.content.BroadcastReceiver
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import android.content.pm.PackageInstaller.SessionParams
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.util.Log
import android.widget.Toast
import androidx.core.content.IntentCompat
import kotlin.concurrent.thread

/**
 * Brings this app up to date. The Mac has the phone's app of its own version with it, says which one that is, and hands it over
 * on the same sealed line. Once the owner has let this app install apps, Android asks nothing more, and the new one takes the place
 * of this one while the phone lies unused. All here runs on the main thread.
 */
class Updates(private val app: App) {
    private val main = Handler(Looper.getMainLooper())
    private val jobs = app.getSystemService(JobScheduler::class.java)
    private val here = app.packageManager.getPackageInfo(app.packageName, 0).longVersionCode
    private val newest get() = app.kept.newest
    private val file get() = app.shelf.app(newest)
    private val waiting = ArrayList<(Boolean) -> Unit>()
    private var isWanted = false
    private var hasFailed = false
    /** Hears when Android is done with it, if it has not taken the place of this app. */
    private var over = {}

    val own get() = name(here)
    val other get() = name(newest)
    val isThere get() = newest > here

    fun mayInstall() = app.packageManager.canRequestPackageInstalls()

    /** Whether it needs nothing of the owner. Android can do so since version 12, and where it asked after all, it is not tried again. */
    val goesAlone get() = Build.VERSION.SDK_INT >= 31 && mayInstall() && app.kept.stuck != newest

    /** What the page shows of it. */
    val state get() = if (!isThere) "" else if (isWanted) "busy" else if (hasFailed) "failed" else if (goesAlone) "soon" else "new"

    /** The Mac says this on every new line, so it need not be remembered what is still to be done. */
    fun heard(version: Long) {
        if (version != newest) {
            app.kept.newest = version
            hasFailed = false
            app.window?.sayPhone()
        }
        if (isThere && goesAlone) fetch { if (it) plan() }
    }

    private fun fetch(done: (Boolean) -> Unit) {
        val file = file
        if (file.exists()) return done(true)
        waiting += done
        if (waiting.size > 1) return
        app.line.ask("GET", "/app.apk", wait = WAIT) { said ->
            if (said.status == 200) app.shelf.keep(file, said.body)
            main.post { waiting.toList().also { waiting.clear() }.forEach { it(file.exists()) } }
        }
    }

    private fun plan() {
        if (jobs.getPendingJob(JOB) == null) jobs.schedule(JobInfo.Builder(JOB, ComponentName(app, UpdateJob::class.java)).setRequiresDeviceIdle(true).build())
    }

    /** The phone lies unused, so nobody notices that the app is gone for a moment. */
    fun takeQuietly(done: () -> Unit) {
        if (!isThere || !goesAlone || app.isOpen || !file.exists()) return done()
        over = done
        install()
    }

    /** The owner wants it now. */
    fun take() {
        if (!isThere || isWanted) return
        isWanted = true
        hasFailed = false
        app.window?.sayPhone()
        fetch { isHere ->
            if (isHere) return@fetch install()
            Toast.makeText(app, if (app.line.state == State.NO_NET) R.string.no_net else R.string.no_mac, Toast.LENGTH_LONG).show()
            ended(false)
        }
    }

    private fun install() {
        val file = file
        val isWanted = isWanted
        thread {
            try {
                app.kept.reopen = isWanted
                val installer = app.packageManager.packageInstaller
                installer.mySessions.forEach { installer.abandonSession(it.sessionId) }
                val how = SessionParams(SessionParams.MODE_FULL_INSTALL).apply {
                    setAppPackageName(app.packageName)
                    if (Build.VERSION.SDK_INT >= 31) setRequireUserAction(SessionParams.USER_ACTION_NOT_REQUIRED)
                }
                installer.openSession(installer.createSession(how)).use { session ->
                    session.openWrite("app", 0, file.length()).use { out ->
                        file.inputStream().use { it.copyTo(out) }
                        session.fsync(out)
                    }
                    // Android writes into this what came of it.
                    val flags = PendingIntent.FLAG_UPDATE_CURRENT or if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0
                    session.commit(PendingIntent.getBroadcast(app, 0, Intent(app, Installed::class.java), flags).intentSender)
                }
            } catch (e: Exception) {
                // Whatever this phone has against it, the app goes on as it is.
                Log.w("Agent Chat", "The new version was not installed", e)
                main.post { ended(true) }
            }
        }
    }

    /** Android wants a yes from the owner. Only an open window can ask for it. */
    fun asks(question: Intent) {
        val window = app.window
        if (isWanted && app.isOpen && window != null) window.startActivity(question) else ended(false)
    }

    /** The window in which Android has asked is gone. */
    fun letGo() { if (isWanted) ended(false) }

    /** It is still this version. Not by itself again: it would come to nothing each time that the phone lies unused. */
    fun ended(hasFailed: Boolean) {
        this.hasFailed = hasFailed && isWanted
        if (!isWanted) app.kept.stuck = newest
        app.kept.reopen = false
        isWanted = false
        over()
        over = {}
        app.window?.sayPhone()
    }

    companion object {
        private const val JOB = 1
        private const val WAIT = 15_000L

        /** 301 is 0.3.1, as build.gradle.kts counts. */
        fun name(version: Long) = "${version / 10_000}.${version / 100 % 100}.${version % 100}"
    }
}

/** Android calls this when nobody has used the phone for a while. */
class UpdateJob : JobService() {
    override fun onStartJob(job: JobParameters): Boolean {
        (application as App).updates.takeQuietly { jobFinished(job, false) }
        return true
    }

    override fun onStopJob(job: JobParameters) = false
}

/** What came of it. After a success nobody hears this: the new app starts with Wake. */
class Installed : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val updates = (context.applicationContext as App).updates
        when (intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)) {
            PackageInstaller.STATUS_SUCCESS -> {}
            PackageInstaller.STATUS_PENDING_USER_ACTION -> IntentCompat.getParcelableExtra(intent, Intent.EXTRA_INTENT, Intent::class.java)?.let(updates::asks)
            // The owner said no.
            PackageInstaller.STATUS_FAILURE_ABORTED -> updates.ended(false)
            else -> updates.ended(true)
        }
    }
}
