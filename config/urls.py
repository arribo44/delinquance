from django.conf import settings
from django.urls import include, path

urlpatterns = [path("", include("tableau.urls"))]
if settings.EXPLORATEUR_ACTIF:
    urlpatterns.append(path("explorateur/", include("explorateur.urls")))

if settings.DEBUG:
    # Aperçu des pages d'erreur, inaccessible en production
    from tableau.views import apercu_erreur
    urlpatterns.append(path("_erreurs/<int:code>/", apercu_erreur))

handler400 = "tableau.views.requete_invalide"
handler403 = "tableau.views.acces_refuse"
handler404 = "tableau.views.page_introuvable"
handler500 = "tableau.views.erreur_serveur"
