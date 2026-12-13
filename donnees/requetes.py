"""
Requêtes SQL du dashboard.

Toutes les valeurs venant de l'utilisateur sont passées en paramètres ($nom) ;
seuls des fragments SQL constants sont insérés dans le texte des requêtes.

Méthode de calcul des totaux (validée par tests/test_officiel.py contre la base
départementale officielle) :
- les arrondissements de Paris, Lyon et Marseille sont exclus, ces villes figurant
  aussi en commune entière ;
- les communes sous secret statistique (est_diffuse = 'ndiff') sont complétées par
  complement_info_nombre (moyenne publiée par le SSMSI) ;
- le taux est recalculé : nombre / population (ou logements pour les cambriolages) × 1000.
"""

import pandas as pd

from .base import cache_par_version, flux, requete, requete_lignes
from .texte import normaliser

CAMBRIOLAGES = "Cambriolages de logement"
DENOMINATEUR = f"CASE WHEN indicateur = '{CAMBRIOLAGES}' THEN insee_log ELSE insee_pop END"
NOMBRE_COMPLETE = "coalesce(nombre, complement_info_nombre)"

# Strates de population pour comparer une commune à des communes de taille comparable
STRATES = [
    (0, 2_000, "moins de 2 000 habitants"),
    (2_000, 10_000, "2 000 à 10 000 habitants"),
    (10_000, 50_000, "10 000 à 50 000 habitants"),
    (50_000, 200_000, "50 000 à 200 000 habitants"),
    (200_000, 10**9, "plus de 200 000 habitants"),
]

COLONNES_EXPORT = [
    "annee", "CODGEO_2026", "nom_commune", "COD_DPT", "LIB_DPT", "LIB_REGION",
    "indicateur", "famille", "unite_de_compte", "est_diffuse", "est_arrondissement",
    "nombre", "complement_info_nombre", "taux_pour_mille", "insee_pop", "insee_log",
]


def strate_de(population):
    if population is None or pd.isna(population):
        return None
    for bas, haut, libelle in STRATES:
        if bas <= population < haut:
            return bas, haut, libelle
    return None


def clause_where(f, prefixe=""):
    """Clause WHERE paramétrée à partir d'un objet Filtres.

    Années, types et unité vides excluent tout ; régions, départements et familles
    ne filtrent que s'ils sont renseignés.
    """
    p = prefixe
    clauses = [
        f"list_contains($annees, {p}annee)",
        f"list_contains($indicateurs, {p}indicateur)",
        f"{p}unite_de_compte = $unite",
    ]
    params = {"annees": list(f.annees), "indicateurs": list(f.indicateurs), "unite": f.unite}
    if f.regions:
        clauses.append(f"list_contains($regions, {p}LIB_REGION)")
        params["regions"] = list(f.regions)
    if f.deps:
        clauses.append(f"list_contains($deps, {p}COD_DPT)")
        params["deps"] = list(f.deps)
    if f.familles:
        clauses.append(f"list_contains($familles, {p}famille)")
        params["familles"] = list(f.familles)
    return " AND ".join(clauses), params


# ---------------------------------------------------------------------------
# Métadonnées et options des filtres
# ---------------------------------------------------------------------------

@cache_par_version(maxsize=2)
def metadonnees():
    """Informations sur la source (fichier, SHA-1, ressource data.gouv, date de construction)"""
    try:
        lignes = requete_lignes("SELECT cle, valeur FROM metadonnees")
    except Exception:  # base construite par une ancienne version du script
        return {}
    return dict(lignes)


@cache_par_version(maxsize=2)
def options():
    """Valeurs possibles des filtres"""
    def distinct(col):
        return [r[0] for r in requete_lignes(f"SELECT DISTINCT {col} FROM delinquance ORDER BY 1")]

    deps = requete("""
        SELECT DISTINCT COD_DPT AS DEP, LIB_DPT, COD_REGION, LIB_REGION
        FROM delinquance ORDER BY DEP
    """)
    familles = {}
    for famille, indicateur in requete_lignes("SELECT famille, indicateur FROM familles ORDER BY 1, 2"):
        familles.setdefault(famille, []).append(indicateur)
    unite_par_indicateur = dict(requete_lignes("SELECT DISTINCT indicateur, unite_de_compte FROM delinquance"))
    indicateurs = distinct("indicateur")
    return {
        "annees": distinct("annee"),
        "unites": distinct("unite_de_compte"),
        "indicateurs": indicateurs,
        "unite_par_indicateur": unite_par_indicateur,
        "familles": distinct("famille"),
        "familles_mapping": familles,
        "famille_par_indicateur": {i: f for f, inds in familles.items() for i in inds},
        "regions": distinct("LIB_REGION"),
        "deps": deps.to_dict("records"),
        "dep_libelle": {d["DEP"]: f"{d['LIB_DPT']} ({d['LIB_REGION']})" for d in deps.to_dict("records")},
    }


# ---------------------------------------------------------------------------
# Onglet national / régional
# ---------------------------------------------------------------------------

@cache_par_version(maxsize=200)
def agregats(f):
    """Agrégat de base année × type × département (arrondissements exclus, secret complété)"""
    where, params = clause_where(f)
    return requete(f"""
        SELECT annee, indicateur, famille,
               COD_DPT AS DEP, LIB_DPT, COD_REGION, LIB_REGION,
               coalesce(sum({NOMBRE_COMPLETE}), 0) AS nombre,
               coalesce(sum(nombre), 0) AS nombre_diffuse,
               sum({DENOMINATEUR}) AS denominateur,
               count(*) AS nb_lignes,
               count(*) FILTER (WHERE est_diffuse = 'ndiff') AS nb_non_diffusees
        FROM delinquance
        WHERE {where} AND NOT est_arrondissement
        GROUP BY ALL
    """, params)


@cache_par_version(maxsize=200)
def top_lignes(f, limite=100):
    """Les lignes communales les plus importantes (arrondissements exclus : pas de doublon)"""
    where, params = clause_where(f, "d.")
    return requete(f"""
        SELECT d.annee, d.CODGEO_2026, c.nom_commune, d.COD_DPT AS DEP, d.LIB_DPT,
               d.indicateur, d.famille, d.nombre, d.taux_pour_mille
        FROM delinquance d
        LEFT JOIN communes c USING (CODGEO_2026)
        WHERE {where} AND NOT d.est_arrondissement
        ORDER BY d.nombre DESC NULLS LAST
        LIMIT {int(limite)}
    """, params)


def compter_export(f):
    where, params = clause_where(f)
    return requete_lignes(f"SELECT count(*) FROM delinquance WHERE {where}", params)[0][0]


def flux_export(f):
    """Toutes les lignes filtrées, par lots (l'export est produit en flux)"""
    where, params = clause_where(f, "d.")
    colonnes = ", ".join("c.nom_commune" if c == "nom_commune" else f"d.{c}" for c in COLONNES_EXPORT)
    return flux(f"""
        SELECT {colonnes}
        FROM delinquance d
        LEFT JOIN communes c USING (CODGEO_2026)
        WHERE {where}
        ORDER BY d.annee, d.CODGEO_2026, d.indicateur
    """, params)


def synthese(df, par):
    """Somme des nombres et taux pour 1000 par groupe, à partir de l'agrégat de base"""
    groupe = df.groupby(par)[["nombre", "denominateur"]].sum()
    groupe["taux_pour_mille"] = taux_pour_mille(groupe["nombre"], groupe["denominateur"])
    return groupe[["nombre", "taux_pour_mille"]]


def taux_pour_mille(nombre, denominateur):
    """Nombre pour 1000 habitants (ou logements) ; NaN si le dénominateur est nul"""
    return (1000 * nombre / denominateur.replace(0, float("nan"))).astype(float)


# ---------------------------------------------------------------------------
# Communes
# ---------------------------------------------------------------------------

@cache_par_version(maxsize=2)
def index_communes():
    """Index des communes pour la recherche (gardé côté serveur)"""
    df = requete("SELECT * FROM communes_index")
    df["nom_commune"] = df["nom_commune"].fillna(df["CODGEO_2026"])
    df["cle"] = df["nom_commune"].map(normaliser)
    return df.set_index("CODGEO_2026", drop=False)


def rechercher_communes(terme, limite=20):
    """Communes dont le nom contient le terme, ou dont le code INSEE commence par lui.

    Ordre : nom exact, puis nom commençant par le terme, puis population décroissante.
    """
    terme = terme.strip()[:60]
    cle = normaliser(terme)
    if len(cle) < 2:
        return []
    index = index_communes()
    masque = index["cle"].str.contains(cle, regex=False) | index["CODGEO_2026"].str.startswith(terme.upper())
    res = index[masque].copy()
    res["_exact"] = res["cle"] == cle
    res["_debut"] = res["cle"].str.startswith(cle)
    res = res.sort_values(["_exact", "_debut", "population"], ascending=[False, False, False]).head(limite)
    return [
        {"code": r.CODGEO_2026, "nom": r.nom_commune, "dep": r.DEP, "lib_dpt": r.LIB_DPT,
         "population": None if pd.isna(r.population) else int(r.population)}
        for r in res.itertuples()
    ]


@cache_par_version(maxsize=200)
def detail_commune(code, annees, indicateurs):
    """Lignes de la commune (année × type) pour les années et types sélectionnés"""
    return requete(f"""
        SELECT annee, indicateur, famille, est_diffuse, nombre, taux_pour_mille,
               {DENOMINATEUR} AS denominateur
        FROM delinquance
        WHERE CODGEO_2026 = $code AND list_contains($annees, annee)
              AND list_contains($indicateurs, indicateur)
        ORDER BY annee, indicateur
    """, {"code": code, "annees": list(annees), "indicateurs": list(indicateurs)})


@cache_par_version(maxsize=200)
def references(dep, strate, annees, indicateurs):
    """Nombre et dénominateur du département, de la France et des communes de la même
    strate de population, par année et type (même méthode que l'onglet national)."""
    bas, haut = strate if strate else (-1, -1)
    return requete(f"""
        SELECT d.annee, d.indicateur,
               sum({NOMBRE_COMPLETE}) FILTER (WHERE d.COD_DPT = $dep) AS nombre_departement,
               sum({DENOMINATEUR}) FILTER (WHERE d.COD_DPT = $dep) AS denominateur_departement,
               sum({NOMBRE_COMPLETE}) AS nombre_france,
               sum({DENOMINATEUR}) AS denominateur_france,
               sum({NOMBRE_COMPLETE}) FILTER (WHERE ci.population >= $bas AND ci.population < $haut)
                   AS nombre_strate,
               sum({DENOMINATEUR}) FILTER (WHERE ci.population >= $bas AND ci.population < $haut)
                   AS denominateur_strate
        FROM delinquance d
        JOIN communes_index ci USING (CODGEO_2026)
        WHERE list_contains($annees, d.annee) AND list_contains($indicateurs, d.indicateur)
              AND NOT d.est_arrondissement
        GROUP BY ALL
    """, {"dep": dep, "bas": bas, "haut": haut, "annees": list(annees), "indicateurs": list(indicateurs)})


@cache_par_version(maxsize=50)
def classement(f):
    """Nombre et taux par commune selon les filtres.

    Seules les communes dont toutes les lignes sélectionnées sont diffusées sont
    classées (un total partiellement sous secret serait tronqué). Arrondissements exclus.
    """
    where, params = clause_where(f, "d.")
    return requete(f"""
        SELECT d.CODGEO_2026, ci.nom_commune, ci.DEP, ci.LIB_DPT, ci.population,
               sum(d.nombre) AS nombre,
               1000 * sum(d.nombre) / nullif(sum(CASE WHEN d.indicateur = '{CAMBRIOLAGES}'
                                                      THEN d.insee_log ELSE d.insee_pop END), 0)
                   AS taux_pour_mille
        FROM delinquance d
        JOIN communes_index ci USING (CODGEO_2026)
        WHERE {where} AND NOT d.est_arrondissement
        GROUP BY ALL
        HAVING count(d.nombre) = count(*)
    """, params)
