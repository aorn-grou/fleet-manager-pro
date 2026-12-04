"""Application installable (PWA) : manifeste, service worker, page hors connexion."""
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.templatetags.static import static
from django.views.decorators.cache import cache_control

def _version():
    """Change à chaque mise à jour des fichiers : l'ancien cache de l'application est vidé."""
    try:
        return "fm-" + static("css/app.css").split(".")[-2][-12:]
    except Exception:
        return "fm-v2"


@cache_control(max_age=3600)
def manifeste(request):
    data = {
        "name": "Fleet Manager Pro — MMT", "short_name": "Fleet MMT",
        "description": "Gestion intelligente du parc automobile",
        "id": "/", "start_url": "/", "scope": "/", "display": "standalone", "orientation": "any",
        "background_color": "#F8FAFC", "theme_color": "#0F172A", "lang": "fr",
        "icons": [
            {"src": static("pwa/icon-192.png"), "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": static("pwa/icon-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": static("pwa/icon-maskable-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
        "shortcuts": [
            {"name": "Nouvelle demande de déplacement", "url": "/m/demandes/nouveau/"},
            {"name": "Nouveau ravitaillement", "url": "/m/ravitaillements/nouveau/"},
            {"name": "Assistant intelligent", "url": "/assistant/"},
        ],
    }
    return JsonResponse(data, content_type="application/manifest+json", json_dumps_params={"ensure_ascii": False})


@cache_control(no_cache=True)
def service_worker(request):
    fichiers = [static(f) for f in ["css/app.css", "css/acces.css", "vendor/inter.css", "vendor/lucide.min.js",
                                     "vendor/chart.umd.min.js", "pwa/icon-192.png", "img/logo-mmt.png"]]
    js = f"""
const CACHE = "{_version()}";
const FICHIERS = {fichiers!r};
self.addEventListener("install", e => {{ e.waitUntil(caches.open(CACHE).then(c => c.addAll(FICHIERS.concat(["/hors-ligne/"]))).then(() => self.skipWaiting())); }});
self.addEventListener("activate", e => {{ e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim())); }});
self.addEventListener("fetch", e => {{
  const r = e.request;
  if (r.method !== "GET") return;
  const url = new URL(r.url);
  if (url.origin !== location.origin) return;
  if (url.pathname.startsWith("/static/")) {{
    e.respondWith(caches.match(r).then(m => m || fetch(r).then(rep => {{ const c = rep.clone(); caches.open(CACHE).then(k => k.put(r, c)); return rep; }})));
    return;
  }}
  // Pages : toujours depuis le serveur (données à jour, rien de confidentiel en cache).
  if (r.mode === "navigate") e.respondWith(fetch(r).catch(() => caches.match("/hors-ligne/")));
}});
"""
    rep = HttpResponse(js, content_type="application/javascript; charset=utf-8")
    rep["Service-Worker-Allowed"] = "/"
    return rep


def hors_ligne(request):
    return render(request, "interface/hors_ligne.html")
