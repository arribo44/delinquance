"""API JSON et page de l'explorateur de tables"""

import functools
import json
import logging

import duckdb
from django.core.exceptions import RequestDataTooBig
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET, require_POST

from donnees.base import BaseIntrouvable, DelaiDepasse

from .moteur import TABLE_DEFAUT, RequeteInvalide, explorateur

logger = logging.getLogger(__name__)


def api(vue):
    """Erreurs converties en JSON ; seuls nos propres messages sont renvoyés au client"""
    @functools.wraps(vue)
    def enveloppe(request, *args, **kwargs):
        try:
            return JsonResponse(vue(request, *args, **kwargs))
        except RequeteInvalide as e:
            return JsonResponse({"error": str(e)}, status=400)
        except RequestDataTooBig:
            return JsonResponse({"error": "Requête trop volumineuse"}, status=413)
        except DelaiDepasse:
            return JsonResponse({"error": "Requête trop longue : affiner les filtres"}, status=503)
        except BaseIntrouvable:
            return JsonResponse({"error": "Base de données introuvable"}, status=503)
        except duckdb.Error:
            logger.exception("Erreur DuckDB dans l'explorateur")
            return JsonResponse({"error": "Erreur interne"}, status=500)
    return enveloppe


def corps_json(request):
    """Corps JSON obligatoire (refus des formulaires envoyés depuis un autre site)"""
    if request.content_type != "application/json":
        raise RequeteInvalide("Content-Type application/json attendu")
    try:
        demande = json.loads(request.body or b"{}")
    except (ValueError, UnicodeDecodeError):
        raise RequeteInvalide("JSON invalide") from None
    if not isinstance(demande, dict):
        raise RequeteInvalide("Objet JSON attendu")
    return demande


@require_GET
def page(request):
    return render(request, "explorateur/index.html")


@require_GET
@api
def tables(request):
    return {"tables": explorateur.tables(), "default": TABLE_DEFAUT}


@require_GET
@api
def schema(request):
    return explorateur.schema(request.GET.get("table", TABLE_DEFAUT))


@require_POST
@api
def lignes(request):
    return explorateur.lignes(corps_json(request))


@require_POST
@api
def facettes(request):
    return explorateur.facettes(corps_json(request))
