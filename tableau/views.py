"""Vues du tableau de bord : national/régional, communes, fiche commune, export, API"""

import csv
import functools
import hashlib
import io
import logging
import threading

import pandas as pd
from django.conf import settings
from django.http import Http404, HttpResponseRedirect, JsonResponse, StreamingHttpResponse
from django.shortcuts import render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET

from donnees import datagouv, fraicheur, graphiques, requetes
from donnees.base import BaseIntrouvable, DelaiDepasse
from donnees.filtres import UNITE_LIBELLES, indicateurs_de, libelles, lire_filtres

from .templatetags.format_fr import nombre

logger = logging.getLogger(__name__)
_exports = threading.BoundedSemaphore(settings.EXPORTS_SIMULTANES)
NB_DEPS_GRAPHIQUE = 30
TAILLE_CLASSEMENT = 50


def gere_erreurs_donnees(vue):
    """Base absente ou requête trop longue : page (ou JSON) explicite, code 503"""
    @functools.wraps(vue)
    def enveloppe(request, *args, **kwargs):
        try:
            return vue(request, *args, **kwargs)
        except BaseIntrouvable:
            cause, delai = "base", 300
            message = "Les données sont en cours de préparation ou de mise à jour."
            logger.error("Base DuckDB introuvable : %s", settings.DUCKDB_FILE)
        except DelaiDepasse:
            cause, delai = "delai", 30
            message = "La requête a pris trop de temps."
            logger.warning("Délai dépassé sur %s", request.path)
        if request.path.startswith("/api/"):
            reponse = JsonResponse({"error": message}, status=503)
        else:
            reponse = page_indisponible(request, cause)
        reponse["Retry-After"] = str(delai)
        return reponse
    return enveloppe


# ---------------------------------------------------------------------------
# Contexte commun : filtres de la barre latérale
# ---------------------------------------------------------------------------

def contexte_filtres(request):
    opts = requetes.options()
    f = lire_filtres(request.GET, opts)
    indicateurs_unite = indicateurs_de(opts, f.unite)
    familles_unite = [fa for fa in opts["familles"]
                      if any(i in indicateurs_unite for i in opts["familles_mapping"].get(fa, []))]
    types_dispo = [i for i in indicateurs_unite
                   if not f.familles or opts["famille_par_indicateur"].get(i) in f.familles]
    deps_dispo = [d for d in opts["deps"] if not f.regions or d["LIB_REGION"] in f.regions]

    resume = [f"unité « {f.unite} »"]
    if len(f.annees) < len(opts["annees"]):
        resume.append(f"{len(f.annees)} année(s)")
    if f.regions:
        resume.append(f"{len(f.regions)} région(s)")
    resume.append(f"{len(f.deps)} département(s)" if f.deps else "tous les départements")
    if f.familles:
        resume.append(f"{len(f.familles)} famille(s)")
    resume.append(f"{len(f.indicateurs)} type(s)")

    return opts, f, {
        "f": f,
        "opts": opts,
        "unites": [u for u in UNITE_LIBELLES if u in opts["unites"]],
        "familles_unite": familles_unite,
        "types_dispo": types_dispo,
        "deps_dispo": deps_dispo,
        "resume_filtres": ", ".join(resume),
        "query_filtres": f.query_string(),
        **libelles(f),
    }


def notes_methodologiques(f, agg, total, taux_label):
    notes = []
    nb_lignes = agg["nb_lignes"].sum()
    if nb_lignes and total and agg["nb_non_diffusees"].sum():
        part_ndiff = agg["nb_non_diffusees"].sum() / nb_lignes
        part_estimee = 1 - agg["nombre_diffuse"].sum() / total
        notes.append(
            f"{part_ndiff:.0%} des lignes communales sont sous secret statistique (5 faits ou moins sur "
            f"3 années successives). Leur valeur est complétée par la moyenne départementale publiée par "
            f"le SSMSI, soit {part_estimee:.0%} du total : les totaux départementaux correspondent "
            "ainsi aux chiffres officiels.")
    if f.unite == "Mis en cause":
        notes.append("Un même mis en cause peut être compté dans plusieurs communes : les totaux obtenus "
                     "par addition des communes sont légèrement surestimés (environ +0,3 % par rapport à "
                     "la base départementale officielle).")
    if "Escroqueries et fraudes aux moyens de paiement" in f.indicateurs:
        notes.append("Les victimes d'escroqueries sont comptées dans leur commune de résidence, et non "
                     "dans la commune des faits.")
    if taux_label == "pour 1000 habitants ou logements":
        notes.append("Le taux des cambriolages est calculé pour 1000 logements, celui des autres types "
                     "pour 1000 habitants : le taux moyen mélange ces deux bases.")
    return [n.replace("%", " %") for n in notes]


def valeur(x):
    """Nombre Python (ou None) à partir d'une valeur pandas/numpy"""
    return None if x is None or pd.isna(x) else float(x)


# ---------------------------------------------------------------------------
# Vue nationale / régionale
# ---------------------------------------------------------------------------

@require_GET
@gere_erreurs_donnees
def national(request):
    opts, f, ctx = contexte_filtres(request)
    mesure = request.GET.get("carte") if request.GET.get("carte") in ("taux", "nombre") else "taux"
    ctx.update(page="national", mesure=mesure)
    if not f.complet:
        return render(request, "tableau/national.html", ctx)

    nombre_label, taux_label = ctx["nombre_label"], ctx["taux_label"]
    agg = requetes.agregats(f)
    annuel = requetes.synthese(agg, "annee").reset_index()
    annuel["variation_nombre"] = annuel["nombre"].pct_change()
    annuel["variation_taux"] = annuel["taux_pour_mille"].pct_change()

    total = agg["nombre"].sum()
    denominateur = agg["denominateur"].sum()
    evolution = None
    if len(annuel) >= 2 and annuel["nombre"].iloc[0]:
        evolution = annuel["nombre"].iloc[-1] / annuel["nombre"].iloc[0] - 1

    par_dep = agg.groupby("DEP").agg(LIB_DPT=("LIB_DPT", "first"), LIB_REGION=("LIB_REGION", "first"),
                                     nombre=("nombre", "sum"), denominateur=("denominateur", "sum"))
    par_dep["taux_pour_mille"] = requetes.taux_pour_mille(par_dep["nombre"], par_dep["denominateur"])
    par_dep["libelle"] = par_dep.index + " - " + par_dep["LIB_DPT"]
    colonne = "taux_pour_mille" if mesure == "taux" else "nombre"
    titre_mesure = f"Taux {taux_label}" if mesure == "taux" else nombre_label
    deps_tries = par_dep.sort_values(colonne, ascending=False)
    deps_graphique = deps_tries.head(NB_DEPS_GRAPHIQUE).reset_index()
    outre_mer = par_dep[par_dep.index.str.startswith("97")].reset_index()

    types = agg.groupby(["famille", "indicateur"], as_index=False)["nombre"].sum()
    top5 = types.nlargest(5, "nombre")
    par_famille = agg.groupby("famille", as_index=False)["nombre"].sum()
    evolution_types = agg.groupby(["annee", "indicateur"], as_index=False)["nombre"].sum()

    ctx.update(
        total=total,
        moyenne=annuel["nombre"].mean(),
        taux_moyen=1000 * total / denominateur if denominateur else None,
        evolution=evolution,
        premiere_annee=annuel["annee"].iloc[0] if len(annuel) else None,
        derniere_annee=annuel["annee"].iloc[-1] if len(annuel) else None,
        notes=notes_methodologiques(f, agg, total, taux_label),
        annuel=annuel.to_dict("records"),
        outre_mer=outre_mer.to_dict("records"),
        deps_tronques=len(par_dep) > NB_DEPS_GRAPHIQUE,
        top=requetes.top_lignes(f).to_dict("records"),
        titre_mesure=titre_mesure,
        graphiques={
            "spark_nombre": graphiques.mini_courbe(annuel.set_index("annee")["nombre"]),
            "spark_taux": graphiques.mini_courbe(annuel.set_index("annee")["taux_pour_mille"].fillna(0)),
            "top5": graphiques.barres(top5, "nombre", "indicateur", nombre_label, hauteur=220),
            "familles": graphiques.anneau(par_famille, nombre_label),
            "evolution": graphiques.courbe(evolution_types, "nombre", nombre_label,
                                           couleur="indicateur" if len(f.indicateurs) > 1 else None),
            "carte": graphiques.carte_departements(par_dep, mesure, titre_mesure),
            "departements": graphiques.barres(
                deps_graphique, colonne, "libelle", titre_mesure,
                format_x=",.2f" if mesure == "taux" else ",.0f",
                hauteur=max(160, 18 * len(deps_graphique))),
            "evolution_taux": graphiques.courbe(annuel, "taux_pour_mille", f"Taux {taux_label}", hauteur=260),
            "chaleur": graphiques.carte_chaleur(types, nombre_label) if len(f.indicateurs) > 1 else None,
        },
    )
    return render(request, "tableau/national.html", ctx)


# ---------------------------------------------------------------------------
# Communes : recherche et classement
# ---------------------------------------------------------------------------

def lire_entier(get, nom, defaut, minimum=0, maximum=10**8):
    try:
        return max(minimum, min(int(get.get(nom, defaut)), maximum))
    except (TypeError, ValueError):
        return defaut


@require_GET
@gere_erreurs_donnees
def communes(request):
    opts, f, ctx = contexte_filtres(request)
    terme = request.GET.get("q", "").strip()[:60]
    critere = "nombre" if request.GET.get("critere") == "nombre" else "taux"
    population_min = lire_entier(request.GET, "pop_min", 10_000)
    ctx.update(page="communes", terme=terme, critere=critere, population_min=population_min,
               resultats=requetes.rechercher_communes(terme) if len(terme) >= 2 else None)

    if f.complet:
        df = requetes.classement(f)
        colonne = "taux_pour_mille" if critere == "taux" else "nombre"
        df = (df[df["population"].fillna(0) >= population_min]
              .sort_values(colonne, ascending=False).head(TAILLE_CLASSEMENT).reset_index(drop=True))
        df.insert(0, "rang", df.index + 1)
        ctx["classement"] = df.to_dict("records")
    return render(request, "tableau/communes.html", ctx)


@require_GET
@gere_erreurs_donnees
def commune(request, code):
    opts, f, ctx = contexte_filtres(request)
    index = requetes.index_communes()
    if code not in index.index:
        raise Http404("Commune inconnue")
    info = index.loc[code]
    strate = requetes.strate_de(info["population"])
    infos = {k: (None if not isinstance(v, str) and pd.isna(v) else v) for k, v in info.to_dict().items()}
    ctx.update(page="communes", code=code, info=infos, strate=strate[2] if strate else None, taux_commune=None)
    if not f.complet:
        return render(request, "tableau/commune.html", ctx)

    nombre_label, taux_label = ctx["nombre_label"], ctx["taux_label"]
    detail = requetes.detail_commune(code, f.annees, f.indicateurs)
    diffuse = detail[detail["est_diffuse"] == "diff"]
    ctx.update(
        nb_secret=len(detail) - len(diffuse),
        detail=detail.assign(diffusion=detail["est_diffuse"].map(
            {"diff": "Diffusé", "ndiff": "Secret statistique"})).to_dict("records"),
    )
    if diffuse.empty:
        return render(request, "tableau/commune.html", ctx)

    refs = requetes.references(info["DEP"], strate[:2] if strate else None, f.annees, f.indicateurs)
    # Comparaison sur le même panier : années × types diffusés pour la commune
    panier = set(zip(diffuse["annee"], diffuse["indicateur"], strict=True))
    refs = refs[[k in panier for k in zip(refs["annee"], refs["indicateur"], strict=True)]]

    def serie(nombre, denominateur):
        return refs.groupby("annee")[[nombre, denominateur]].sum().set_axis(["nombre", "denominateur"], axis=1)

    series = {"Commune": diffuse.groupby("annee")[["nombre", "denominateur"]].sum(),
              "Département": serie("nombre_departement", "denominateur_departement"),
              "France": serie("nombre_france", "denominateur_france")}
    if strate:
        series[f"Communes de {strate[2]}"] = serie("nombre_strate", "denominateur_strate")
    taux = {niveau: (1000 * s["nombre"].sum() / s["denominateur"].sum()) if s["denominateur"].sum() else None
            for niveau, s in series.items()}

    comparaisons = []
    for niveau, t in taux.items():
        if niveau == "Commune":
            continue
        ecart = round(taux["Commune"] - t, 2) + 0.0 if None not in (t, taux["Commune"]) else None
        comparaisons.append({"niveau": niveau, "taux": t, "ecart": ecart})

    evolution_taux = pd.concat([
        s.assign(niveau=niveau, taux_pour_mille=requetes.taux_pour_mille(s["nombre"], s["denominateur"]))
        for niveau, s in series.items()
    ]).reset_index()
    ctx.update(
        taux_commune=taux["Commune"],
        nombre_commune=diffuse["nombre"].sum(),
        comparaisons=comparaisons,
        graphiques={
            "taux": graphiques.courbe(evolution_taux, "taux_pour_mille", f"Taux {taux_label}",
                                      couleur="niveau", titre_couleur="Niveau"),
            "types": graphiques.courbe(diffuse, "nombre", nombre_label, couleur="indicateur"),
        },
    )
    return render(request, "tableau/commune.html", ctx)


# ---------------------------------------------------------------------------
# Export CSV (en flux, borné)
# ---------------------------------------------------------------------------

def cellule_sure(v):
    """Neutralise les formules dans les tableurs (injection CSV) ; booléens et nombres inchangés"""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


@require_GET
@gere_erreurs_donnees
def export_csv(request):
    opts, f, ctx = contexte_filtres(request)
    ctx["page"] = "national"
    if not f.complet:
        return render(request, "erreur.html", {**ctx, "titre": "Export impossible",
                      "message": "Sélectionner au moins une année et un type de délinquance."}, status=400)
    nb = requetes.compter_export(f)
    if nb > settings.EXPORT_MAX_LIGNES:
        return render(request, "erreur.html", {
            **ctx, "titre": "Export trop volumineux",
            "message": f"La sélection compte {nombre(nb)} lignes, au-delà de la limite de "
                       f"{nombre(settings.EXPORT_MAX_LIGNES)} lignes. Réduire les années, départements ou types."},
            status=413)
    if not _exports.acquire(blocking=False):
        return trop_de_requetes(request, cause="exports", attente=30)

    def lignes():
        try:
            tampon = io.StringIO()
            ecrivain = csv.writer(tampon)
            tampon.write("﻿")  # BOM : accents corrects à l'ouverture dans Excel
            for i, lot in enumerate(requetes.flux_export(f)):
                if i == 0:
                    ecrivain.writerow(lot)  # en-têtes
                else:
                    ecrivain.writerows([cellule_sure(v) for v in ligne] for ligne in lot)
                yield tampon.getvalue()
                tampon.seek(0)
                tampon.truncate()
        finally:
            _exports.release()

    reponse = StreamingHttpResponse(lignes(), content_type="text/csv; charset=utf-8")
    reponse["Content-Disposition"] = 'attachment; filename="delinquance_selection.csv"'
    return reponse


# ---------------------------------------------------------------------------
# Sources et téléchargements
# ---------------------------------------------------------------------------

REFERENTIELS_LOCAUX = [
    ("v_commune_2025.csv", "Code officiel géographique (INSEE) : noms des communes et arrondissements"),
    ("v_departement_2026.csv", "Code officiel géographique (INSEE) : départements"),
    ("v_region_2026.csv", "Code officiel géographique (INSEE) : régions"),
    ("departements_france.geojson", "Contours des départements métropolitains (carte)"),
]


@functools.lru_cache(maxsize=16)
def _sha1_fichier(chemin, _mtime):
    """Empreinte d'un fichier local, recalculée seulement s'il change (clé : date de modification)"""
    h = hashlib.sha1(usedforsecurity=False)
    with open(chemin, "rb") as f:
        for bloc in iter(lambda: f.read(1 << 20), b""):
            h.update(bloc)
    return h.hexdigest()


def sha1_local(motif):
    """SHA-1 du fichier local le plus récent correspondant au motif (dans DATAS/), ou None"""
    fichiers = sorted((settings.BASE_DIR / "DATAS").glob(motif))
    if not fichiers:
        return None
    return _sha1_fichier(str(fichiers[-1]), fichiers[-1].stat().st_mtime_ns)


def usage_ressource(r, sha1_base, sha1_dep):
    """Rôle du fichier publié sur ce site et état de la copie locale : (classe, libellé, détail)"""
    if r.code == "COM" and r.format == "parquet":
        if sha1_base and r.sha1 == sha1_base:
            return "a_jour", "Utilisé par ce site · à jour", "La base du site a été construite à partir de ce fichier."
        return ("nouvelle_version", "Utilisé par ce site · nouvelle version",
                "Une version plus récente est publiée : la base du site sera mise à jour.")
    if r.code == "COM":
        return "neutre", "Même contenu", "Les mêmes données communales, dans un autre format."
    if r.code == "DEP" and r.est_donnee:
        etat = " · à jour" if sha1_dep and r.sha1 == sha1_dep else ""
        return ("reference", "Référence de contrôle" + etat,
                "Les totaux du site sont vérifiés automatiquement contre ces chiffres officiels.")
    if r.est_donnee:
        return "neutre", "Non utilisé par ce site", ""
    if r.type == "documentation":
        return "reference", "Notice méthodologique", "Définitions des indicateurs, secret statistique, méthode."
    return "neutre", "Publication", ""


@require_GET
def sources(request):
    ctx = {"page": "sources", "url_jeu": datagouv.url_jeu()}
    try:
        opts = requetes.options()
        f = lire_filtres(request.GET, opts)
        meta = requetes.metadonnees()
        ctx.update(f=f, query_filtres=f.query_string(), meta=meta, **libelles(f))
    except BaseIntrouvable:
        meta = {}
        ctx["base_absente"] = True

    try:
        jeu, perime = datagouv.jeu_de_donnees()
    except datagouv.DataGouvIndisponible:
        jeu, perime = None, False
    ctx.update(jeu=jeu, liste_ancienne=perime, verification_active=settings.DATAGOUV_VERIFIER,
               fraicheur=fraicheur.verifier() if meta else None)

    if jeu:
        sha1_base, sha1_dep = meta.get("source_sha1"), sha1_local("delinquance_dep_*.csv")
        lignes = [{"r": r, "usage": usage_ressource(r, sha1_base, sha1_dep)} for r in jeu["ressources"]]
        ordre = {"COM": 0, "DEP": 1, "REG": 2, "COM COMPL": 3}
        ctx["donnees"] = sorted((ligne for ligne in lignes if ligne["r"].est_donnee),
                                key=lambda ligne: (ordre.get(ligne["r"].code, 9), ligne["r"].format != "parquet"))
        # Notice méthodologique d'abord, puis les atlas du plus récent au plus ancien
        documents = sorted((ligne for ligne in lignes if not ligne["r"].est_donnee),
                           key=lambda ligne: ligne["r"].titre, reverse=True)
        ctx["documents"] = sorted(documents, key=lambda ligne: ligne["r"].type != "documentation")

    ctx["referentiels"] = [
        {"nom": nom, "role": role, "taille": (settings.BASE_DIR / "DATAS" / nom).stat().st_size}
        for nom, role in REFERENTIELS_LOCAUX if (settings.BASE_DIR / "DATAS" / nom).exists()
    ]
    return render(request, "tableau/sources.html", ctx)


# ---------------------------------------------------------------------------
# API JSON
# ---------------------------------------------------------------------------

@require_GET
@gere_erreurs_donnees
def api_communes(request):
    terme = request.GET.get("q", "")
    if len(terme.strip()) < 2:
        return JsonResponse({"resultats": []})
    return JsonResponse({"resultats": requetes.rechercher_communes(terme)})


@require_GET
@gere_erreurs_donnees
def api_fraicheur(request):
    return JsonResponse(fraicheur.verifier())


# ---------------------------------------------------------------------------
# Pages d'erreur
# ---------------------------------------------------------------------------

@require_GET
def choisir_theme(request):
    """Mémorise le thème choisi (cookie) puis revient à la page d'origine.

    Utilisé sans JavaScript ; avec JavaScript, le cookie est posé dans la page.
    Le thème est pris dans une liste fermée et le retour se fait uniquement
    vers un chemin local (pas de redirection ouverte).
    """
    codes = {code for code, _ in settings.THEMES}
    theme = request.GET.get("t", "")
    suivant = request.GET.get("suivant", "/")
    if not (suivant.startswith("/") and not suivant.startswith("//") and "\\" not in suivant
            and url_has_allowed_host_and_scheme(suivant, allowed_hosts=None)):
        suivant = "/"
    response = HttpResponseRedirect(suivant)
    if theme in codes:
        response.set_cookie(settings.THEME_COOKIE, theme, max_age=365 * 24 * 3600,
                            samesite="Lax", secure=request.is_secure(), httponly=False)
    return response


def requete_invalide(request, exception=None):
    """400 : requête mal formée ou nom d'hôte refusé (ALLOWED_HOSTS).

    Le gabarit n'utilise que des liens relatifs et ne reprend rien de la requête :
    l'hôte refusé n'est ni réaffiché ni utilisé pour construire une adresse.
    """
    if _est_api(request):
        return JsonResponse({"error": "Requête invalide."}, status=400)
    return render(request, "erreurs/400.html", status=400)


def acces_refuse(request, exception=None):
    """403 : accès interdit"""
    if _est_api(request):
        return JsonResponse({"error": "Accès refusé."}, status=403)
    return render(request, "erreurs/403.html", {"cause": "acces"}, status=403)


def echec_csrf(request, reason=""):
    """403 : jeton CSRF absent ou expiré (CSRF_FAILURE_VIEW). La raison technique va au journal."""
    logger.warning("Échec CSRF sur %s : %s", request.path[:200], reason)
    if _est_api(request):
        return JsonResponse({"error": "Jeton de sécurité expiré : recharger la page."}, status=403)
    return render(request, "erreurs/403.html", {"cause": "csrf"}, status=403)


def trop_de_requetes(request, cause="debit", attente=60):
    """429 : limite de débit par adresse IP, ou trop d'exports simultanés"""
    if _est_api(request):
        response = JsonResponse({"error": "Trop de requêtes : réessayer dans un instant."}, status=429)
    else:
        response = render(request, "erreurs/429.html", {"cause": cause, "attente": attente}, status=429)
    response["Retry-After"] = str(attente)
    return response


def _est_api(request):
    return "/api/" in request.path


def page_introuvable(request, exception=None):
    """404 : lien erroné, commune inconnue…"""
    return render(request, "erreurs/404.html", {"chemin": request.path[:200]}, status=404)


def erreur_serveur(request):
    """500 : gabarit sans accès aux données (elles peuvent être la cause de l'erreur)"""
    return render(request, "erreurs/500.html", {"chemin": request.path[:200]}, status=500)


def page_indisponible(request, cause="base"):
    """503 : base absente (reconstruction en cours) ou requête trop longue"""
    # Lien « revenir » : chemin local uniquement (un « //hote » mènerait vers un autre site)
    chemin = request.path if request.path.startswith("/") and not request.path.startswith("//") else "/"
    return render(request, "erreurs/503.html", {"cause": cause, "chemin": chemin[:200]}, status=503)


def apercu_erreur(request, code):
    """Aperçu des pages d'erreur en développement (DEBUG uniquement, voir config/urls.py)"""
    if code == 400:
        return requete_invalide(request)
    if code == 403:
        if request.GET.get("cause") == "csrf":
            return echec_csrf(request, "aperçu")
        return acces_refuse(request)
    if code == 429:
        return trop_de_requetes(request, request.GET.get("cause", "debit"))
    if code == 404:
        return page_introuvable(request)
    if code == 500:
        return erreur_serveur(request)
    return page_indisponible(request, request.GET.get("cause", "base"))
