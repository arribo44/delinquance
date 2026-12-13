from django.urls import path

from . import views

urlpatterns = [
    path("", views.page, name="explorateur"),
    path("api/tables", views.tables),
    path("api/schema", views.schema),
    path("api/rows", views.lignes),
    path("api/facets", views.facettes),
]
