package com.shglory.sourovhassan

import android.app.Activity
import android.webkit.WebView
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import org.json.JSONObject
import java.util.concurrent.Executors

/** The page's order requests go to the engine on this phone instead of the server. */
private const val HOOK = """
(function(){
  if (window.top !== window) return;
  const real = window.fetch.bind(window), wait = {};
  let seq = 0;
  SHGN.onmessage = (e) => { const m = JSON.parse(e.data); wait[m.id](JSON.parse(m.data)); delete wait[m.id]; };
  const phone = (fn, arg) => new Promise((done) => {
    const id = ++seq; wait[id] = done; SHGN.postMessage(JSON.stringify({ id, fn, arg: arg || '' }));
  });
  const reply = (d) => new Response(JSON.stringify(d), { headers: { 'Content-Type': 'application/json' } });
  window.fetch = async (input, init) => {
    const u = new URL(typeof input === 'string' ? input : input.url, location.href);
    if (u.origin !== location.origin || u.pathname !== '/api.php') return real(input, init);
    if (!init || String(init.method || 'GET').toUpperCase() !== 'POST') {
      const login = await real('/app_order.php', { cache: 'no-store' });
      return login.ok ? reply(await phone('dashboard')) : login;
    }
    const body = JSON.parse(init.body);
    if (body.action === 'stop') return reply(await phone('stop', String(body.id)));
    body.running = await phone('active');
    if (!Array.isArray(body.running)) return reply(body.running);
    const r = await real('/app_order.php', { method: 'POST', headers: init.headers, body: JSON.stringify(body) });
    const allowed = await r.json();
    return reply(allowed.ok ? await phone('create', JSON.stringify(allowed)) : allowed);
  };
  document.addEventListener('DOMContentLoaded', () => {
    const s = document.createElement('style');
    s.textContent = 'a[href^="/order.php"]{display:none!important}';
    document.head.appendChild(s);
  });
})();
"""

private val io = Executors.newFixedThreadPool(2)
private val ALLOWED = setOf("create", "stop", "active", "dashboard")

/** False if this phone's WebView is too old; the page must then not be loaded. */
fun attachBridge(activity: Activity, web: WebView): Boolean {
    if (!WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER) ||
        !WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)
    ) return false
    val origin = setOf("https://$HOST")
    WebViewCompat.addWebMessageListener(web, "SHGN", origin) { _, message, _, isMainFrame, proxy ->
        val m = runCatching { JSONObject(message.data ?: "") }.getOrNull()
        val fn = m?.optString("fn")
        if (isMainFrame && m != null && fn in ALLOWED) {
            io.execute {
                val data = Engine.call(activity, fn!!, m.optString("arg"))
                val answer = JSONObject().put("id", m.optInt("id")).put("data", data).toString()
                activity.runOnUiThread { runCatching { proxy.postMessage(answer) } }
            }
        }
    }
    WebViewCompat.addDocumentStartJavaScript(web, HOOK, origin)
    return true
}
