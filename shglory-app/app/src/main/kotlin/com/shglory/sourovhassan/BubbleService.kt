package com.shglory.sourovhassan

import android.annotation.SuppressLint
import android.app.*
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.drawable.GradientDrawable
import android.os.*
import android.view.*
import android.webkit.CookieManager
import android.widget.*
import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.Executors
import kotlin.math.abs
import kotlin.math.hypot

class BubbleService : Service() {
    private val main = Handler(Looper.getMainLooper())
    private val io = Executors.newSingleThreadExecutor()
    private lateinit var wm: WindowManager
    private lateinit var ua: String
    private var bubble: View? = null
    private var target: TextView? = null
    private var panel: View? = null
    private var info: TextView? = null
    private var toggle: TextView? = null
    private var active = listOf<JSONObject>()
    private var busy = false
    private var folded = false
    private var bx = 0
    private var by = 300

    private fun px(v: Int) = (v * resources.displayMetrics.density).toInt()
    private val screenW get() = resources.displayMetrics.widthPixels
    private val screenH get() = resources.displayMetrics.heightPixels

    override fun onBind(i: Intent?) = null

    override fun onCreate() {
        super.onCreate()
        wm = getSystemService(WINDOW_SERVICE) as WindowManager
        ua = userAgent(this)
        getSystemService(NotificationManager::class.java)
            .createNotificationChannel(NotificationChannel("b", "SH GLORY", NotificationManager.IMPORTANCE_MIN))
        val n = Notification.Builder(this, "b").setSmallIcon(R.drawable.icon).setContentTitle("SH GLORY বট এই ফোনে চলছে").build()
        if (Build.VERSION.SDK_INT >= 34) startForeground(1, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
        else startForeground(1, n)
    }

    override fun onStartCommand(i: Intent?, flags: Int, startId: Int): Int {
        if (i?.action == "show") show() else hide()
        return START_NOT_STICKY
    }

    private fun params(w: Int, h: Int, x: Int, y: Int) = WindowManager.LayoutParams(
        w, h, WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
        WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS or
            WindowManager.LayoutParams.FLAG_WATCH_OUTSIDE_TOUCH,
        PixelFormat.TRANSLUCENT
    ).apply { gravity = Gravity.TOP or Gravity.START; this.x = x; this.y = y }

    private fun shape(color: Int, radius: Int) = GradientDrawable().apply {
        setColor(color)
        cornerRadius = px(radius).toFloat()
        setStroke(px(2), Color.rgb(255, 196, 0))
    }

    @SuppressLint("ClickableViewAccessibility")
    private fun show() {
        if (bubble != null) return
        val v = ImageView(this).apply { setImageResource(R.drawable.logo_round) }
        val size = px(54)
        val p = params(size, size, bx, by)
        var downX = 0f
        var downY = 0f
        var startX = 0
        var startY = 0
        var moved = false
        var near = false
        v.setOnTouchListener { _, e ->
            when (e.action) {
                MotionEvent.ACTION_DOWN -> {
                    main.removeCallbacks(fold)
                    v.alpha = 1f
                    downX = e.rawX; downY = e.rawY; startX = p.x; startY = p.y
                    moved = false; near = false
                }
                MotionEvent.ACTION_MOVE -> {
                    if (!moved && hypot(e.rawX - downX, e.rawY - downY) > px(8)) {
                        moved = true
                        closePanel()
                        showTarget()
                    }
                    if (moved) {
                        p.x = startX + (e.rawX - downX).toInt()
                        p.y = (startY + (e.rawY - downY).toInt()).coerceIn(0, screenH - size)
                        wm.updateViewLayout(v, p)
                        near = hypot(e.rawX - screenW / 2f, e.rawY - (screenH - px(90))) < px(100)
                        target?.scaleX = if (near) 1.35f else 1f
                        target?.scaleY = if (near) 1.35f else 1f
                    }
                }
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                    removeTarget()
                    if (near) {
                        stopSelf()
                    } else if (moved) {
                        folded = false
                        p.x = if (p.x + size / 2 < screenW / 2) 0 else screenW - size
                        wm.updateViewLayout(v, p)
                        bx = p.x; by = p.y
                        main.postDelayed(fold, 2500)
                    } else if (e.action == MotionEvent.ACTION_UP) {
                        if (folded) {
                            folded = false
                            p.x = if (p.x < screenW / 2) 0 else screenW - size
                            wm.updateViewLayout(v, p)
                            main.postDelayed(fold, 2500)
                        } else if (panel == null) openPanel() else closePanel()
                    }
                }
            }
            true
        }
        wm.addView(v, p)
        bubble = v
        folded = false
        main.postDelayed(fold, 2500)
        main.post(poll)
    }

    /** Tucks half of the bubble into the screen edge. */
    private val fold = Runnable {
        val v = bubble
        if (v != null && panel == null) {
            val p = v.layoutParams as WindowManager.LayoutParams
            p.x = if (p.x < screenW / 2) -p.width / 2 else screenW - p.width / 2
            v.alpha = 0.65f
            folded = true
            wm.updateViewLayout(v, p)
        }
    }

    private fun showTarget() {
        val t = TextView(this).apply {
            text = "✕"
            textSize = 24f
            gravity = Gravity.CENTER
            setTextColor(Color.WHITE)
            background = shape(Color.argb(200, 180, 20, 20), 40)
        }
        wm.addView(t, params(px(64), px(64), screenW / 2 - px(32), screenH - px(122)))
        target = t
    }

    private fun removeTarget() {
        target?.let { wm.removeView(it) }
        target = null
    }

    private fun button(label: String, color: Int, click: () -> Unit) = TextView(this).apply {
        text = label
        gravity = Gravity.CENTER
        setTextColor(Color.WHITE)
        setPadding(px(8), px(8), px(8), px(8))
        background = shape(color, 20)
        setOnClickListener { click() }
    }

    @SuppressLint("ClickableViewAccessibility")
    private fun openPanel() {
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(px(12), px(10), px(12), px(10))
            background = shape(Color.argb(240, 30, 8, 2), 16)
        }
        info = TextView(this).apply { setTextColor(Color.WHITE); textSize = 13f; text = "লোড হচ্ছে…" }
        toggle = button("Stop", Color.rgb(170, 30, 20)) { control() }
        val row = LinearLayout(this)
        row.addView(toggle, LinearLayout.LayoutParams(0, -2, 1f).apply { rightMargin = px(8) })
        row.addView(button("Open", Color.rgb(190, 100, 0)) {
            closePanel()
            startActivity(Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP))
        }, LinearLayout.LayoutParams(0, -2, 1f))
        box.addView(info)
        box.addView(row, LinearLayout.LayoutParams(-1, -2).apply { topMargin = px(8) })
        box.setOnTouchListener { _, e -> if (e.action == MotionEvent.ACTION_OUTSIDE) closePanel(); false }
        val width = px(210)
        val x = if (bx < screenW / 2) px(8) else screenW - width - px(8)
        val y = if (by + px(220) < screenH) by + px(60) else by - px(160)
        wm.addView(box, params(width, -2, x, y))
        panel = box
        main.removeCallbacks(poll)
        main.post(poll)
    }

    private fun closePanel() {
        panel?.let { wm.removeView(it) }
        panel = null
        if (bubble != null) main.postDelayed(fold, 2500)
    }

    private val poll: Runnable = object : Runnable {
        override fun run() {
            refresh()
            main.removeCallbacks(this)
            main.postDelayed(this, if (panel != null) 4000 else 60000)
        }
    }

    private fun refresh() {
        if (busy) return
        io.execute {
            val data = runCatching { JSONObject(Engine.call(this, "dashboard")) }.getOrNull()
            main.post { render(data) }
        }
    }

    private fun render(d: JSONObject?) {
        val orders = d?.optJSONArray("orders")
        if (d == null || orders == null) {
            info?.text = d?.optString("message") ?: "সংযোগ নেই"
            return
        }
        val all = (0 until orders.length()).map { orders.getJSONObject(it) }
        active = all.filter { it.optString("status") in listOf("queued", "starting", "running") }
        val glory = all.distinctBy { it.optString("guild_id") }.sumOf { it.optJSONObject("daily")?.optInt("gained") ?: 0 }
        val stats = d.optJSONObject("stats") ?: JSONObject()
        val playing = stats.optInt("playing")
        val waiting = (stats.optInt("online") - playing).coerceAtLeast(0)
        info?.text = "আজকের গ্লোরি: $glory\nম্যাচে আছে: $playing\nস্টার্ট দেয়নি: $waiting"
        toggle?.text = if (active.isEmpty()) "Start" else "Stop"
    }

    private fun control() {
        if (busy) return
        if (active.isEmpty()) {
            info?.text = "অ্যাপ খুলে অর্ডার দিন"
            return
        }
        busy = true
        info?.text = "অপেক্ষা করুন…"
        val running = active
        io.execute {
            running.forEach { Engine.call(this, "stop", it.optInt("id").toString()) }
            main.post {
                busy = false
                refresh()
            }
        }
    }

    private fun hide() {
        main.removeCallbacks(poll)
        main.removeCallbacks(fold)
        closePanel()
        removeTarget()
        bubble?.let { wm.removeView(it) }
        bubble = null
    }

    override fun onDestroy() {
        hide()
        io.shutdown()
        super.onDestroy()
    }
}
