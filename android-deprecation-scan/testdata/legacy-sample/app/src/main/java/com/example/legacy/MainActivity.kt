package com.example.legacy

import android.app.ProgressDialog // expect: progress-dialog
import android.content.Intent
import android.os.AsyncTask // expect: async-task
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.preference.PreferenceManager // expect: platform-preference
import android.support.v7.app.AppCompatActivity // expect: support-library
import android.text.Html
import android.view.View
import android.widget.ListView // expect: list-view
import androidx.core.content.ContextCompat
import androidx.core.text.HtmlCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleObserver
import androidx.lifecycle.OnLifecycleEvent
import androidx.lifecycle.ViewModelProviders // expect: viewmodel-providers
import androidx.localbroadcastmanager.content.LocalBroadcastManager // expect: local-broadcast-manager
import androidx.work.WorkManager
import io.reactivex.Observable // expect: rxjava-legacy
import io.reactivex.rxjava3.core.Single
import kotlinx.android.synthetic.main.activity_main.* // expect: kotlin-synthetics
import kotlinx.android.parcel.Parcelize // expect: kotlin-parcelize-old
import kotlinx.coroutines.GlobalScope // expect: global-scope
import kotlinx.coroutines.channels.ConflatedBroadcastChannel // expect: broadcast-channel
import kotlinx.coroutines.launch

@Suppress("DEPRECATION") // expect: suppressed-deprecation
class MainActivity : AppCompatActivity() {

    private val handler = Handler() // expect: handler-no-looper
    private val mainHandler = Handler(Looper.getMainLooper())
    private val channel = ConflatedBroadcastChannel<Int>() // expect: broadcast-channel
    private var dialog: ProgressDialog? = null // expect: progress-dialog

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val vm = ViewModelProviders.of(this).get(MainViewModel::class.java) // expect: viewmodel-providers
        val list = findViewById<ListView>(R.id.list) // expect: find-view-by-id,list-view
        val prefs = PreferenceManager.getDefaultSharedPreferences(this)
        val color = resources.getColor(R.color.primary) // expect: resources-get-color
        val themed = resources.getColor(R.color.primary, theme)
        val ok = ContextCompat.getColor(this, R.color.primary)
        val text = Html.fromHtml("<b>a, b</b>") // expect: html-from-html
        val text2 = Html.fromHtml("<b>a</b>", Html.FROM_HTML_MODE_LEGACY)
        val text3 = HtmlCompat.fromHtml("<b>x</b>", HtmlCompat.FROM_HTML_MODE_LEGACY)
        window.decorView.systemUiVisibility = View.SYSTEM_UI_FLAG_FULLSCREEN // expect: system-ui-visibility
        window.statusBarColor = color // expect: system-bar-color
        val user = intent.getParcelableExtra<User>("user") // expect: parcelable-extra
        val user2 = IntentCompat.getParcelableExtra(intent, "user", User::class.java)
        val name = "abc".toUpperCase() // expect: kotlin-string-case
        val name2 = "abc".uppercase()
        GlobalScope.launch { channel.offer(1) } // expect: global-scope,channel-offer
        LocalBroadcastManager.getInstance(this) // expect: local-broadcast-manager
        startActivityForResult(Intent(this, SubActivity::class.java), 1) // expect: activity-result
        lifecycle.addObserver(object : LifecycleObserver {
            @OnLifecycleEvent(Lifecycle.Event.ON_START) // expect: on-lifecycle-event
            fun onStart() {}
        })
        val size = windowManager.defaultDisplay // expect: display-metrics
        // AsyncTask in a comment is not detected
        val msg = "AsyncTask and Handler() in a string are not detected"
        val raw = """
            startActivityForResult(intent, 1) in a raw string is not detected
        """
        /* Handler() in a block comment /* nested */ is not detected */
        if (Build.VERSION.SDK_INT >= 34) {
            overrideActivityTransition(OVERRIDE_TRANSITION_OPEN, 0, 0)
        } else {
            overridePendingTransition(0, 0) // expect: override-pending-transition
        }
        val legacy = AsyncTask.THREAD_POOL_EXECUTOR // deprecation-scan:ignore[async-task]
        val legacy2 = AsyncTask.SERIAL_EXECUTOR // deprecation-scan:ignore
        // deprecation-scan:ignore-next-line
        val legacy3 = AsyncTask.SERIAL_EXECUTOR
        val legacy4 = AsyncTask.SERIAL_EXECUTOR // deprecation-scan:ignore[other-rule] expect: async-task
        WorkManager.getInstance() // expect: workmanager-get-instance
        WorkManager.getInstance(this)
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) { // expect: activity-result
        super.onActivityResult(requestCode, resultCode, data) // expect: activity-result
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<String>, grantResults: IntArray) { // expect: request-permissions-result
        super.onRequestPermissionsResult(requestCode, permissions, grantResults) // expect: request-permissions-result
    }

    override fun onBackPressed() { // expect: on-back-pressed
        super.onBackPressed() // expect: on-back-pressed
    }

    fun goBack() {
        onBackPressedDispatcher.onBackPressed()
    }

    fun loadAsync() {
        object : AsyncTask<Void, Void, String>() { // expect: async-task
            override fun doInBackground(vararg params: Void?): String = ""
        }.execute()
    }
}

class CustomView(context: Context) : View(context) {
    // display を含むファイルでも MeasureSpec.getSize は検出しない
    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val w = MeasureSpec.getSize(widthMeasureSpec)
        val h = View.MeasureSpec.getSize(heightMeasureSpec)
        super.onMeasure(widthMeasureSpec, heightMeasureSpec)
    }
}

@Parcelize
data class User(val name: String) : Parcelable

@Deprecated("Use newApi()") // expect: project-deprecated
fun oldApi() {}

interface Legacy {
    @JvmDefault // expect: jvm-default
    fun foo() {}
}
