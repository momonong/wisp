"""Probe the Wisp PWA fixture using Linux WebKitGTK and a private Broadway display."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit


CHECK = '''
const href = document.querySelector('link[rel=manifest]').href;
const response = await fetch(href);
if (!response.ok) throw new Error('Manifest unavailable');
const manifest = await response.json();
const scope = new URL(manifest.scope, href).pathname;
const start = new URL(manifest.start_url, href).pathname;
if (scope !== '/wisp/' || start !== scope || manifest.display !== 'standalone') {
  throw new Error('Invalid Wisp application manifest');
}
const features = {secureContext: window.isSecureContext, serviceWorker: 'serviceWorker' in navigator,
  pushManager: 'PushManager' in window, notifications: 'Notification' in window};
function button(text) {
  return [...document.querySelectorAll('button')].find(item => item.textContent === text);
}
const delay = () => new Promise(resolve => setTimeout(resolve, 50));
async function until(test) {
  for (let attempt = 0; attempt < 80; attempt++) {
    if (test()) return;
    await delay();
  }
  throw new Error('Wisp notification preferences did not finish loading');
}
await until(() => button('案件通知'));
button('案件通知').click();
let workerScope = null;
if (Object.values(features).every(Boolean)) {
  await until(() => button('開啟此裝置通知') && !button('開啟此裝置通知').disabled);
  const registration = await navigator.serviceWorker.ready;
  workerScope = new URL(registration.scope).pathname;
  if (workerScope !== scope || new URL(registration.active.scriptURL).pathname !== scope + 'wisp-service-worker.js') {
    throw new Error('Unexpected WebKit service worker scope');
  }
} else {
  await until(() => document.body.textContent.includes('iPad 請把 Wisp 加到主畫面'));
}
return {manifestDisplay: manifest.display, manifestScope: scope, workerScope, features, preferenceBeforeOptIn: true};
'''


def run(url):
    target = urlsplit(url)
    if (target.scheme != 'http' or target.hostname != '127.0.0.1' or not target.port
            or target.username or target.path != '/wisp/'):
        raise ValueError('Expected a disposable loopback Wisp fixture')
    with tempfile.TemporaryDirectory(prefix='wisp-webkit-display-') as runtime:
        os.environ.update(GDK_BACKEND='broadway', BROADWAY_DISPLAY=':8', XDG_RUNTIME_DIR=runtime,
                          WEBKIT_DISABLE_DMABUF_RENDERER='1', NO_AT_BRIDGE='1')
        daemon = subprocess.Popen(['gtk4-broadwayd', '--unixsocket', str(Path(runtime) / 'http.socket'), ':8'],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(60):
                if (Path(runtime) / 'broadway9.socket').exists():
                    break
                if daemon.poll() is not None:
                    raise RuntimeError('Virtual display could not start')
                time.sleep(0.05)
            else:
                raise RuntimeError('Virtual display timed out')
            return evaluate(url)
        finally:
            if daemon.poll() is None:
                daemon.terminate()
                daemon.wait(timeout=3)


def evaluate(url):
    import gi
    gi.require_version('Gtk', '4.0')
    gi.require_version('WebKit', '6.0')
    from gi.repository import GLib, Gtk, WebKit

    Gtk.init()
    window = Gtk.Window()
    view = WebKit.WebView(network_session=WebKit.NetworkSession.new_ephemeral())
    view.get_settings().set_hardware_acceleration_policy(WebKit.HardwareAccelerationPolicy.NEVER)
    window.set_child(view)
    window.present()
    loop = GLib.MainLoop()
    results = []

    def completed(webview, response, _):
        try:
            results.append(json.loads(webview.call_async_javascript_function_finish(response).to_json(0)))
        except GLib.Error as error:
            results.append(RuntimeError(str(error)))
        finally:
            loop.quit()

    def loaded(webview, event):
        if event == WebKit.LoadEvent.FINISHED:
            webview.call_async_javascript_function(CHECK, -1, None, None, None, None, completed, None)

    view.connect('load-changed', loaded)
    view.load_uri(url)
    timeout = GLib.timeout_add_seconds(10, lambda: (loop.quit(), False)[1])
    try:
        loop.run()
        if not results:
            raise RuntimeError('WebKit fixture timed out')
        if isinstance(results[0], Exception):
            raise results[0]
        version = f'{WebKit.get_major_version()}.{WebKit.get_minor_version()}.{WebKit.get_micro_version()}'
        return {'browser': 'webkit-gtk', 'version': version, **results[0]}
    finally:
        if results:
            GLib.source_remove(timeout)
        window.destroy()


if __name__ == '__main__':
    print(json.dumps(run(sys.argv[1]), separators=(',', ':')))
