package com.shglory.sourovhassan

import android.annotation.SuppressLint
import android.content.Context
import android.provider.Settings
import android.webkit.WebSettings
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec
import java.security.MessageDigest

const val HOST = "shglory.sourovdev.xyz"
const val HOME = "https://$HOST/"
private const val KEY = BuildConfig.APP_KEY

private fun ByteArray.hex() = joinToString("") { "%02x".format(it) }

@SuppressLint("HardwareIds")
fun userAgent(c: Context): String {
    val raw = Settings.Secure.getString(c.contentResolver, Settings.Secure.ANDROID_ID) + "|" + c.packageName
    val id = MessageDigest.getInstance("SHA-256").digest(raw.toByteArray()).hex()
    val mac = Mac.getInstance("HmacSHA256").apply { init(SecretKeySpec(KEY.toByteArray(), "HmacSHA256")) }
    return "${WebSettings.getDefaultUserAgent(c)} SHGLORY/$id SIG/${mac.doFinal(id.toByteArray()).hex()}"
}
