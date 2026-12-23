package {{ cookiecutter.org_name_2 }}.{{ cookiecutter.package_name }}

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.BroadcastReceiver
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.widget.RemoteViews
import org.json.JSONObject
import java.io.File

/**
 * TakGroq home-screen widgets.
 *
 * The flet (Python) app writes two small JSON files into its private
 * storage, which on Android is <filesDir>/data:
 *
 *  - widgets.json   — the state snapshot every widget renders
 *  - widget-nav.json — where a widget tap wants the app to open
 *
 * The native side has no bridge into the Python runtime, so widgets
 * refresh (a) on the system's periodic tick (30 min), (b) whenever the
 * app is opened or resumed — MainActivity pushes an update then, and
 * (c) instantly on a widget tap, via TakWidgetTapReceiver.
 */
object TakWidgets {

    const val EXTRA_OPEN = "takgroq_open"

    fun stateFile(context: Context): File {
        val data = File(context.filesDir, "data")
        return File(data, "widgets.json")
    }

    fun navFile(context: Context): File {
        val data = File(context.filesDir, "data")
        return File(data, "widget-nav.json")
    }

    fun readState(context: Context): JSONObject? {
        return try {
            val f = stateFile(context)
            if (!f.isFile) null else JSONObject(f.readText())
        } catch (_: Exception) {
            null
        }
    }

    /** Fallback view when the app hasn't written state yet. */
    private fun placeholder(context: Context, layout: Int, title: String): RemoteViews {
        val rv = RemoteViews(context.packageName, layout)
        rv.setTextViewText(R.id.tak_title, title)
        rv.setTextViewText(R.id.tak_line, "Open TakGroq once to fill this widget")
        rv.setViewVisibility(R.id.tak_sub, android.view.View.GONE)
        return rv
    }

    private fun optStr(o: JSONObject?, key: String, fallback: String = "—"): String {
        val v = o?.optString(key) ?: ""
        return if (v.isBlank()) fallback else v
    }

    // ------------------------------------------------------------- status
    fun buildStatus(context: Context, st: JSONObject?): RemoteViews {
        val rv = RemoteViews(context.packageName, R.layout.tak_widget_status)
        val s = st?.optJSONObject("status")
        if (st == null || s == null) return placeholder(context, R.layout.tak_widget_status, "TakGroq Status")
        rv.setTextViewText(R.id.tak_title, "TAKGROQ · STATUS")
        rv.setTextViewText(R.id.tak_line, optStr(s, "line", "All good"))
        rv.setTextViewText(R.id.tak_sub, optStr(s, "sub", ""))
        rv.setTextViewText(R.id.tak_stat1, optStr(s, "waiting", "0"))
        rv.setTextViewText(R.id.tak_stat1_label, "waiting")
        rv.setTextViewText(R.id.tak_stat2, optStr(s, "chats", "0"))
        rv.setTextViewText(R.id.tak_stat2_label, "chats")
        rv.setTextViewText(R.id.tak_stat3, optStr(s, "next", "—"))
        rv.setTextViewText(R.id.tak_stat3_label, "next run")
        return rv
    }

    // -------------------------------------------------------------- queue
    fun buildQueue(context: Context, st: JSONObject?): RemoteViews {
        val rv = RemoteViews(context.packageName, R.layout.tak_widget_queue)
        val q = st?.optJSONObject("queue")
        if (st == null || q == null) return placeholder(context, R.layout.tak_widget_queue, "TakGroq Queue")
        val total = q.optInt("total", 0)
        rv.setTextViewText(R.id.tak_title, "TAKGROQ · QUEUE")
        if (total == 0) {
            rv.setTextViewText(R.id.tak_line, "Nothing waiting")
            rv.setTextViewText(R.id.tak_sub, "Messages sent mid-reply appear here")
        } else {
            rv.setTextViewText(R.id.tak_line, "$total waiting")
            rv.setTextViewText(R.id.tak_sub, optStr(q, "chat") + ": " + optStr(q, "preview", "…"))
        }
        return rv
    }

    // ---------------------------------------------------------- schedules
    fun buildSchedule(context: Context, st: JSONObject?): RemoteViews {
        val rv = RemoteViews(context.packageName, R.layout.tak_widget_schedule)
        val sc = st?.optJSONObject("schedules")
        if (st == null || sc == null) return placeholder(context, R.layout.tak_widget_schedule, "TakGroq Scheduled")
        rv.setTextViewText(R.id.tak_title, "TAKGROQ · SCHEDULED")
        val msg = sc.optString("message", "")
        if (msg.isBlank()) {
            rv.setTextViewText(R.id.tak_line, "No scheduled messages")
            rv.setTextViewText(R.id.tak_sub, "Tap to set one up")
        } else {
            rv.setTextViewText(R.id.tak_line, msg)
            rv.setTextViewText(R.id.tak_sub, optStr(sc, "when") + " · " + optStr(sc, "chat", "chat"))
        }
        return rv
    }

    // ------------------------------------------------------------- limits
    fun buildLimits(context: Context, st: JSONObject?): RemoteViews {
        val rv = RemoteViews(context.packageName, R.layout.tak_widget_limits)
        val l = st?.optJSONObject("limits")
        if (st == null || l == null) return placeholder(context, R.layout.tak_widget_limits, "TakGroq Limits")
        rv.setTextViewText(R.id.tak_title, "TAKGROQ · LIMITS")
        if (!l.optBoolean("fresh", false)) {
            rv.setTextViewText(R.id.tak_line, "No data yet")
            rv.setTextViewText(R.id.tak_sub, "Limits arrive with your first reply")
            rv.setProgressBar(R.id.tak_bar, 100, 0, false)
        } else {
            rv.setTextViewText(R.id.tak_line, optStr(l, "req", "0 / 0") + " requests")
            rv.setTextViewText(R.id.tak_sub, optStr(l, "tok", "0") + " tokens · " + optStr(l, "req_reset", ""))
            rv.setProgressBar(R.id.tak_bar, 100, l.optInt("req_pct", 0), false)
        }
        return rv
    }

    // -------------------------------------------------------------- quick
    fun buildQuick(context: Context, st: JSONObject?): RemoteViews {
        val rv = RemoteViews(context.packageName, R.layout.tak_widget_quick)
        val qk = st?.optJSONObject("quick")
        if (st == null || qk == null) return placeholder(context, R.layout.tak_widget_quick, "TakGroq Quick prompt")
        rv.setTextViewText(R.id.tak_title, "TAKGROQ · QUICK PROMPT")
        val chat = qk.optString("chat", "")
        rv.setTextViewText(R.id.tak_line, if (chat.isBlank()) "Pick a chat in the app" else "Ask " + chat)
        rv.setTextViewText(R.id.tak_sub, "Tap to type — busy chats queue it")
        return rv
    }

    // -------------------------------------------------------------- taps
    fun tapIntent(context: Context, open: String): PendingIntent {
        val i = Intent(context, TakWidgetTapReceiver::class.java)
        i.putExtra(EXTRA_OPEN, open)
        return PendingIntent.getBroadcast(
            context, open.hashCode(), i,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
    }

    /** Push fresh RemoteViews for every TakGroq widget instance. */
    fun updateAll(context: Context) {
        val st = readState(context)
        val mgr = AppWidgetManager.getInstance(context)
        fun push(cls: Class<*>, build: (Context, JSONObject?) -> RemoteViews,
                 layout: Int, open: String) {
            val ids = mgr.getAppWidgetIds(ComponentName(context, cls))
            if (ids.isEmpty()) return
            val rv = build(context, st)
            rv.setOnClickPendingIntent(R.id.tak_root, tapIntent(context, open))
            mgr.updateAppWidget(ids, rv)
        }
        push(TakStatusWidget::class.java, ::buildStatus, R.layout.tak_widget_status, "status")
        push(TakQueueWidget::class.java, ::buildQueue, R.layout.tak_widget_queue, "queue")
        push(TakScheduleWidget::class.java, ::buildSchedule, R.layout.tak_widget_schedule, "schedules")
        push(TakLimitsWidget::class.java, ::buildLimits, R.layout.tak_widget_limits, "limits")
        push(TakQuickWidget::class.java, ::buildQuick, R.layout.tak_widget_quick, "quick")
    }

    /** Where a widget tap wants the app to land; consumed and deleted. */
    fun pendingNav(context: Context): String? {
        return try {
            val f = navFile(context)
            if (!f.isFile) null else {
                val nav = JSONObject(f.readText()).optString("open", "")
                f.delete()
                nav.ifBlank { null }
            }
        } catch (_: Exception) {
            null
        }
    }

    fun writeNav(context: Context, open: String) {
        try {
            val f = navFile(context)
            f.parentFile?.mkdirs()
            f.writeText("{\"open\": \"${open.replace("\"", "")}\"}")
        } catch (_: Exception) {
        }
    }
}

/** Base: every widget refreshes itself from the state file on any tick. */
open class TakBaseWidgetProvider : AppWidgetProvider() {
    override fun onUpdate(context: Context, mgr: AppWidgetManager, ids: IntArray) {
        TakWidgets.updateAll(context)
    }
}

class TakStatusWidget : TakBaseWidgetProvider()
class TakQueueWidget : TakBaseWidgetProvider()
class TakScheduleWidget : TakBaseWidgetProvider()
class TakLimitsWidget : TakBaseWidgetProvider()
class TakQuickWidget : TakBaseWidgetProvider()

/**
 * Widget tapped: refresh every widget right now, then open the app at the
 * matching page. MainActivity reads the nav file on launch/resume and the
 * Python side routes from there.
 */
class TakWidgetTapReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val open = intent.getStringExtra(TakWidgets.EXTRA_OPEN) ?: "status"
        TakWidgets.writeNav(context, open)
        TakWidgets.updateAll(context)
        val i = Intent(context, MainActivity::class.java)
        i.putExtra(TakWidgets.EXTRA_OPEN, open)
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        try {
            context.startActivity(i)
        } catch (_: Exception) {
        }
    }
}
