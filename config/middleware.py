"""Middlewares de sécurité complémentaires à ceux de Django"""

import time

from django.conf import settings
from django.core.cache import cache
from django.utils.cache import patch_vary_headers


class EntetesSecuriteMiddleware:
    """En-têtes que Django ne pose pas lui-même"""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.setdefault("Permissions-Policy",
                            "camera=(), microphone=(), geolocation=(), payment=(), usb=()")
        response.setdefault("Cross-Origin-Resource-Policy", "same-origin")
        if response.get("Content-Type", "").startswith("text/html"):
            patch_vary_headers(response, ["Cookie"])  # le thème vient d'un cookie
        if request.path.startswith(("/api/", "/explorateur/api/", "/export.csv")):
            response.setdefault("Cache-Control", "no-store")
        return response


class LimiteDebitMiddleware:
    """Limite simple du nombre de requêtes par adresse IP et par fenêtre de temps.

    Compteurs en mémoire du processus (cache local) : suffisant pour un serveur unique.
    Derrière un proxy, REMOTE_ADDR est celle du proxy : y configurer aussi une limite.
    """

    def __init__(self, get_response):
        self.get_response = get_response
        # Préfixes les plus longs d'abord (/explorateur/api/ avant /api/)
        self.limites = sorted(getattr(settings, "LIMITES_DEBIT", {}).items(), key=lambda kv: -len(kv[0]))

    def __call__(self, request):
        for prefixe, (maximum, fenetre) in self.limites:
            if request.path.startswith(prefixe):
                ip = request.META.get("REMOTE_ADDR", "inconnue")
                cle = f"debit:{prefixe}:{ip}:{int(time.time() // fenetre)}"
                cache.add(cle, 0, fenetre)
                try:
                    compte = cache.incr(cle)
                except ValueError:  # clé expirée entre add et incr
                    compte = 1
                if compte > maximum:
                    from tableau.views import trop_de_requetes  # import tardif : évite un cycle au démarrage
                    return trop_de_requetes(request, cause="debit", attente=fenetre)
                break
        return self.get_response(request)
