from django.urls import path, re_path

from . import views

urlpatterns = [
    path("", views.national, name="national"),
    path("communes/", views.communes, name="communes"),
    # Code INSEE : 5 caractères, chiffres ou 2A/2B (Corse)
    re_path(r"^communes/(?P<code>[0-9][0-9AB][0-9]{3})/$", views.commune, name="commune"),
    path("theme/", views.choisir_theme, name="choisir_theme"),
    path("sources/", views.sources, name="sources"),
    path("export.csv", views.export_csv, name="export_csv"),
    path("api/communes", views.api_communes, name="api_communes"),
    path("api/fraicheur", views.api_fraicheur, name="api_fraicheur"),
]
