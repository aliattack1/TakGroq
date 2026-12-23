package {{ cookiecutter.org_name_2 }}.{{ cookiecutter.package_name }}

import android.content.Intent
import android.os.Bundle
import io.flutter.embedding.android.FlutterFragmentActivity

class MainActivity : FlutterFragmentActivity() {

    /**
     * TakGroq home-screen widgets launch the app through
     * TakWidgetTapReceiver, which stashes where the user wants to land in
     * <filesDir>/data/widget-nav.json (the same private dir the Python
     * app uses). The Python side consumes it on start/resume.
     */
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        handleWidgetIntent(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleWidgetIntent(intent)
    }

    private fun handleWidgetIntent(intent: Intent?) {
        val open = intent?.getStringExtra(TakWidgets.EXTRA_OPEN) ?: return
        TakWidgets.writeNav(this, open)
    }

    override fun onResume() {
        super.onResume()
        // the app is (back) in the foreground — widgets may hold stale
        // numbers; refresh them from the state file now
        TakWidgets.updateAll(this)
    }
}
