package com.shglory.sourovhassan

import android.animation.ObjectAnimator
import android.animation.ValueAnimator
import android.annotation.SuppressLint
import android.app.Activity
import android.app.AlertDialog
import android.content.Context
import android.content.Intent
import android.graphics.*
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.Uri
import android.os.*
import android.provider.Settings
import android.view.*
import android.view.animation.LinearInterpolator
import android.view.animation.DecelerateInterpolator
import android.webkit.*
import android.widget.*
import androidx.swiperefreshlayout.widget.SwipeRefreshLayout

/** No bounce, and tells the app whether the touched list is already at its top. */
private const val SCROLL_JS = """
(function(){
  if (window.__shg) return; window.__shg = 1;
  var s = document.createElement('style');
  s.textContent = 'html,body{overscroll-behavior:none}';
  document.documentElement.appendChild(s);
  document.addEventListener('touchstart', function(e){
    var top = window.scrollY <= 0;
    for (var n = e.target; n && n.nodeType === 1; n = n.parentElement) {
      if (n.scrollTop > 0) { top = false; break; }
    }
    SHG.atTop(top);
  }, {capture: true, passive: true});
})();
"""


class MainActivity : Activity() {
    private lateinit var web: WebView
    private lateinit var block: TextView
    private val handler = Handler(Looper.getMainLooper())
    private lateinit var swipe: TopSwipe
    private var failed = false
    private var vpn = false

    private val watch = object : Runnable {
        override fun run() {
            checkVpn()
            handler.postDelayed(this, 1500)
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        if (!BuildConfig.DEBUG) window.setFlags(WindowManager.LayoutParams.FLAG_SECURE, WindowManager.LayoutParams.FLAG_SECURE)
        WebView.setWebContentsDebuggingEnabled(false)
        val root = FrameLayout(this)
        root.fitsSystemWindows = true
        web = WebView(this)
        web.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            allowFileAccess = false
            allowContentAccess = false
            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            userAgentString = userAgent(this@MainActivity)
        }
        web.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(v: WebView, r: WebResourceRequest): Boolean {
                val u = r.url
                if (u.scheme == "https" && u.host == HOST) return false
                if (r.isForMainFrame) open(u)
                return true
            }
            override fun onPageFinished(v: WebView, url: String) {
                swipe.isRefreshing = false
                v.evaluateJavascript(SCROLL_JS, null)
            }
            override fun onReceivedError(v: WebView, r: WebResourceRequest, e: WebResourceError) {
                if (r.isForMainFrame) {
                    failed = true
                    show("ইন্টারনেট সংযোগ নেই\n\nআবার চেষ্টা করতে ট্যাপ করুন")
                }
            }
        }
        web.addJavascriptInterface(object {
            @JavascriptInterface
            fun atTop(value: Boolean) {
                swipe.pageAtTop = value
            }
        }, "SHG")
        web.overScrollMode = View.OVER_SCROLL_NEVER
        web.isVerticalScrollBarEnabled = false
        swipe = TopSwipe(this)
        swipe.addView(web)
        swipe.setColorSchemeColors(Color.rgb(66, 133, 244), Color.rgb(234, 67, 53), Color.rgb(251, 188, 5), Color.rgb(52, 168, 83))
        swipe.setDistanceToTriggerSync((200 * resources.displayMetrics.density).toInt())
        swipe.setOnRefreshListener { web.reload() }
        block = TextView(this).apply {
            gravity = Gravity.CENTER
            textSize = 18f
            setTextColor(Color.WHITE)
            setBackgroundColor(Color.rgb(20, 3, 0))
            setPadding(60, 60, 60, 60)
            visibility = View.GONE
            isClickable = true
            setOnClickListener {
                if (!vpn && failed) {
                    failed = false
                    visibility = View.GONE
                    web.reload()
                }
            }
        }
        root.addView(swipe)
        root.addView(block)
        val splash = splash()
        root.addView(splash)
        setContentView(root)
        if (attachBridge(this, web)) web.loadUrl(HOME) else show("Android System WebView আপডেট করুন")
        startEngine()
        handler.postDelayed({
            splash.animate().alpha(0f).setDuration(400).withEndAction { root.removeView(splash) }
        }, 2600)
    }

    private fun startEngine() {
        val app = applicationContext
        Thread {
            val result = Engine.start(app)
            runOnUiThread {
                if (isFinishing || isDestroyed) return@runOnUiThread
                if (result == "OK") {
                    Toast.makeText(this, "বট ইঞ্জিন এই ফোনে চালু হয়েছে (ডাটা ও ব্যাটারি খরচ হবে)", Toast.LENGTH_LONG).show()
                } else {
                    AlertDialog.Builder(this).setTitle("ইঞ্জিন চালু হয়নি").setMessage(result).setPositiveButton("OK", null).show()
                }
            }
        }.start()
    }

    private fun splash(): View {
        val dp = resources.displayMetrics.density
        fun px(v: Int) = (v * dp).toInt()
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setBackgroundColor(Color.rgb(20, 3, 0))
            isClickable = true
        }
        val stage = FrameLayout(this)
        val ring = Ring(this)
        val logo = ImageView(this).apply { setImageResource(R.drawable.logo_round) }
        stage.addView(ring, FrameLayout.LayoutParams(px(250), px(250), Gravity.CENTER))
        stage.addView(logo, FrameLayout.LayoutParams(px(222), px(222), Gravity.CENTER))
        val name = TextView(this).apply {
            text = "SH GLORY"
            textSize = 34f
            letterSpacing = 0.18f
            gravity = Gravity.CENTER
            typeface = Typeface.create("sans-serif-black", Typeface.BOLD_ITALIC)
            setTextColor(Color.rgb(255, 204, 0))
            setShadowLayer(24f, 0f, 0f, Color.rgb(255, 80, 0))
        }
        box.addView(stage, LinearLayout.LayoutParams(px(270), px(270)))
        box.addView(name, LinearLayout.LayoutParams(-1, -2).apply { topMargin = px(24) })
        logo.scaleX = 0.2f
        logo.scaleY = 0.2f
        logo.alpha = 0f
        logo.rotation = -180f
        logo.animate().scaleX(1f).scaleY(1f).alpha(1f).rotation(0f).setDuration(1100)
            .setInterpolator(DecelerateInterpolator(2f))
        name.alpha = 0f
        name.translationY = px(40).toFloat()
        name.animate().alpha(1f).translationY(0f).setStartDelay(700).setDuration(700)
        ObjectAnimator.ofFloat(ring, View.ROTATION, 0f, 360f).apply {
            duration = 1400
            repeatCount = ValueAnimator.INFINITE
            interpolator = LinearInterpolator()
            start()
        }
        return box
    }

    @Suppress("DEPRECATION")
    private fun checkVpn() {
        val cm = getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
        val on = cm.allNetworks.any { cm.getNetworkCapabilities(it)?.hasTransport(NetworkCapabilities.TRANSPORT_VPN) == true }
        if (on == vpn) return
        vpn = on
        if (on) {
            web.onPause()
            show("VPN বন্ধ করুন\n\nVPN চালু থাকলে SH GLORY ব্যবহার করা যাবে না")
        } else {
            web.onResume()
            block.visibility = View.GONE
            failed = false
            web.loadUrl(HOME)
        }
    }

    private fun show(message: String) {
        if (vpn && !message.startsWith("VPN")) return
        block.text = message
        block.visibility = View.VISIBLE
    }

    private fun open(u: Uri) {
        if (u.scheme !in listOf("https", "tel", "mailto", "tg", "whatsapp")) return
        try {
            startActivity(Intent(Intent.ACTION_VIEW, u))
        } catch (e: Exception) {
            Toast.makeText(this, "লিংক খোলা গেল না", Toast.LENGTH_SHORT).show()
        }
    }

    override fun onResume() {
        super.onResume()
        handler.post(watch)
        overlay()
    }

    override fun onPause() {
        handler.removeCallbacks(watch)
        CookieManager.getInstance().flush()
        super.onPause()
    }

    private fun overlay() {
        startForegroundService(Intent(this, BubbleService::class.java).setAction("hide"))
        if (Settings.canDrawOverlays(this)) return
        val prefs = getSharedPreferences("app", MODE_PRIVATE)
        if (prefs.getBoolean("asked", false)) return
        prefs.edit().putBoolean("asked", true).apply()
        AlertDialog.Builder(this)
            .setTitle("ভাসমান বাটন চালু করুন")
            .setMessage("অ্যাপের বাইরে থেকেও বট দেখতে ও বন্ধ করতে \"Display over other apps\" অনুমতি দিন।")
            .setPositiveButton("অনুমতি দিন") { _, _ ->
                startActivity(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName")))
            }
            .setNegativeButton("এখন না", null)
            .show()
    }

    override fun onStop() {
        super.onStop()
        if (!isChangingConfigurations && Settings.canDrawOverlays(this)) {
            startService(Intent(this, BubbleService::class.java).setAction("show"))
        }
    }

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() {
        if (block.visibility != View.VISIBLE && web.canGoBack()) web.goBack() else super.onBackPressed()
    }
}

class Ring(context: Context) : View(context) {
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE }
    override fun onDraw(canvas: Canvas) {
        val c = width / 2f
        paint.strokeWidth = width * 0.025f
        paint.shader = SweepGradient(c, c, intArrayOf(Color.TRANSPARENT, Color.RED, Color.YELLOW, Color.TRANSPARENT), null)
        canvas.drawCircle(c, c, c - paint.strokeWidth, paint)
    }
}

/** Refresh starts only if the page and the touched inner list were both at the very top. */
class TopSwipe(context: Context) : SwipeRefreshLayout(context) {
    @Volatile var pageAtTop = false
    private var fromTop = false
    override fun onInterceptTouchEvent(e: MotionEvent): Boolean {
        if (e.actionMasked == MotionEvent.ACTION_DOWN) {
            pageAtTop = false
            fromTop = !canChildScrollUp()
        }
        if (!fromTop) return false
        if (e.actionMasked == MotionEvent.ACTION_MOVE && !pageAtTop) return false
        return super.onInterceptTouchEvent(e)
    }
}
