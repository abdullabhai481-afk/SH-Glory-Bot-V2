package com.shglory.sourovhassan

import android.content.Context
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform

/** The bot engine inside this app. All calls block, so use them off the main thread. */
object Engine {
    private fun boot(c: Context): PyObject {
        synchronized(this) {
            if (!Python.isStarted()) Python.start(AndroidPlatform(c.applicationContext))
        }
        return Python.getInstance().getModule("boot")
    }

    /** "OK", or "ERROR" followed by the reason. */
    fun start(c: Context): String = try {
        boot(c).callAttr("start", c.filesDir.absolutePath, BuildConfig.ENGINE_REPO, BuildConfig.ENGINE_SHA).toString()
    } catch (e: Throwable) {
        "ERROR\n$e"
    }

    /** Runs one of the order functions of boot.py and returns its JSON. */
    fun call(c: Context, fn: String, arg: String = ""): String {
        val state = start(c)
        if (state != "OK") return error(state)
        return try {
            val m = boot(c)
            (if (arg.isEmpty()) m.callAttr(fn) else m.callAttr(fn, arg)).toString()
        } catch (e: Throwable) {
            error("ERROR $e")
        }
    }

    private fun error(message: String) =
        org.json.JSONObject().put("ok", false).put("message", message.take(300)).toString()
}
