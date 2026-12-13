"""
Graphiques : spécifications Vega-Lite produites avec Altair côté serveur,
affichées dans le navigateur par vega-embed (static/js/graphiques.js).
"""

import json
from functools import lru_cache

import altair as alt
import geopandas as gpd
import shapely
from django.conf import settings

HAUTEUR = 360
alt.data_transformers.disable_max_rows()


def _spec(chart):
    return chart.properties(width="container").to_dict()


def courbe(df, y, y_titre, couleur=None, titre_couleur="Type", hauteur=HAUTEUR):
    """Courbe par année, éventuellement une courbe par série"""
    encodage = {
        "x": alt.X("annee:O", title="Année"),
        "y": alt.Y(f"{y}:Q", title=y_titre),
        "tooltip": [alt.Tooltip("annee:O", title="Année"),
                    alt.Tooltip(f"{y}:Q", title=y_titre, format=",.2f")],
    }
    if couleur:
        encodage["color"] = alt.Color(f"{couleur}:N", title=None,
                                      legend=alt.Legend(orient="bottom", columns=1, labelLimit=400))
        encodage["tooltip"].insert(1, alt.Tooltip(f"{couleur}:N", title=titre_couleur))
    return _spec(alt.Chart(df).mark_line(point=True).encode(**encodage).properties(height=hauteur))


def mini_courbe(valeurs):
    """Petite courbe sans axes pour les indicateurs clés"""
    df = valeurs.reset_index()
    df.columns = ["x", "y"]
    return _spec(alt.Chart(df).mark_area(line=True, opacity=0.25).encode(
        x=alt.X("x:O", axis=None), y=alt.Y("y:Q", axis=None),
        tooltip=[alt.Tooltip("x:O", title="Année"), alt.Tooltip("y:Q", title="Valeur", format=",.2f")],
    ).properties(height=48).configure_view(strokeWidth=0))


def barres(df, x, y, x_titre, y_titre=None, format_x=",.0f", hauteur=HAUTEUR):
    """Barres horizontales triées par valeur décroissante"""
    return _spec(alt.Chart(df).mark_bar().encode(
        x=alt.X(f"{x}:Q", title=x_titre),
        y=alt.Y(f"{y}:N", title=y_titre, sort="-x", axis=alt.Axis(labelLimit=320)),
        tooltip=[alt.Tooltip(f"{y}:N", title=y_titre or "Libellé"),
                 alt.Tooltip(f"{x}:Q", title=x_titre, format=format_x)],
    ).properties(height=hauteur))


def anneau(df, nombre_label):
    return _spec(alt.Chart(df).mark_arc(innerRadius=60).encode(
        theta=alt.Theta("nombre:Q"),
        color=alt.Color("famille:N", title="Famille"),
        tooltip=[alt.Tooltip("famille:N", title="Famille"),
                 alt.Tooltip("nombre:Q", title=nombre_label, format=",.0f")],
    ).properties(height=300))


def carte_chaleur(df, nombre_label):
    return _spec(alt.Chart(df).mark_rect().encode(
        x=alt.X("famille:N", title="Famille", axis=alt.Axis(labelAngle=0)),
        y=alt.Y("indicateur:N", title=None, axis=alt.Axis(labelLimit=320)),
        color=alt.Color("nombre:Q", title=nombre_label),  # dégradé : config du thème
        tooltip=[alt.Tooltip("famille:N", title="Famille"),
                 alt.Tooltip("indicateur:N", title="Type"),
                 alt.Tooltip("nombre:Q", title=nombre_label, format=",.0f")],
    ))


@lru_cache(maxsize=1)
def _contours_departements():
    """Contours simplifiés des départements métropolitains (GeoJSON, mis en cache)"""
    gdf = gpd.read_file(settings.DEPARTEMENTS_GEOJSON)
    # Simplification puis arrondi à 0,001° (~100 m) : page bien plus légère, rendu identique
    gdf["geometry"] = shapely.set_precision(gdf["geometry"].simplify(0.005, preserve_topology=True).values, 0.001)
    gdf["code"] = gdf["code"].astype(str).str.zfill(2)
    return json.loads(gdf[["code", "nom", "geometry"]].to_json())["features"]


def carte_departements(par_dep, mesure, titre):
    """Carte choroplèthe : par_dep est indexé par code département,
    avec les colonnes LIB_REGION, nombre et taux_pour_mille."""
    features = []
    for feature in _contours_departements():
        code = feature["properties"]["code"]
        props = dict(feature["properties"])
        if code in par_dep.index:
            ligne = par_dep.loc[code]
            props.update(region=ligne["LIB_REGION"], nombre=float(ligne["nombre"]),
                         taux=None if ligne["taux_pour_mille"] != ligne["taux_pour_mille"]
                         else round(float(ligne["taux_pour_mille"]), 3))
        else:
            props.update(region="Hors sélection", nombre=None, taux=None)
        features.append({"type": "Feature", "geometry": feature["geometry"], "properties": props})

    champ = "taux" if mesure == "taux" else "nombre"
    return _spec(alt.Chart(alt.Data(values=features)).mark_geoshape().encode(  # contours et dégradé : config du thème
        color=alt.Color(f"properties.{champ}:Q", title=titre),
        tooltip=[
            alt.Tooltip("properties.nom:N", title="Département"),
            alt.Tooltip("properties.region:N", title="Région"),
            alt.Tooltip("properties.nombre:Q", title="Nombre", format=",.0f"),
            alt.Tooltip("properties.taux:Q", title="Taux ‰", format=",.2f"),
        ],
    ).project(type="conicConformal").properties(height=560))
