#!/usr/bin/env python3
"""
Dashboard Streamlit pour l'analyse des données de délinquance en France

Les filtres et agrégations sont exécutés par DuckDB : seuls des résultats
agrégés (quelques milliers de lignes au plus) sont transférés vers pandas.
"""

import streamlit as st
import pandas as pd
import altair as alt
from pathlib import Path
import geopandas as gpd
import json
import unicodedata
import duckdb

# Configuration de la page
st.set_page_config(
    page_title="Dashboard délinquance France",
    page_icon=":material/analytics:",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Chemins des données (relatifs à ce script)
DATA_DIR = Path(__file__).resolve().parent / "DATAS"
DUCKDB_FILE = DATA_DIR / "DUCKDB" / "delinquance.duckdb"
DEPARTEMENTS_GEOJSON = DATA_DIR / "departements_france.geojson"

CHART_HEIGHT = 400

# Chaque indicateur a sa propre unité de compte (documentation SSMSI) : additionner
# des indicateurs d'unités différentes n'a pas de sens, on n'en affiche qu'une à la fois.
UNITE_LABELS = {
    'Victime': 'victimes',
    'Victime entendue': 'victimes entendues',
    'Infraction': 'infractions',
    'Véhicule': 'véhicules',
    'Mis en cause': 'mis en cause',
}
UNITE_DEFAUT = 'Victime'


# ============================================================================
# ACCÈS À LA BASE DUCKDB
# ============================================================================

def db_version():
    """Version de la base (date de modification du fichier).

    Elle sert de clé aux caches : quand create_duckdb.py reconstruit la base,
    le dashboard se reconnecte et recalcule tout sans redémarrage.
    """
    try:
        return DUCKDB_FILE.stat().st_mtime_ns
    except FileNotFoundError:
        st.error(f"Base DuckDB introuvable : {DUCKDB_FILE}. Lancer `python DATAS/create_duckdb.py`.",
                 icon=":material/error:")
        st.stop()


@st.cache_resource(max_entries=1)
def get_connection(version):
    """Connexion DuckDB unique (lecture seule) partagée par toutes les sessions, par version de la base"""
    return duckdb.connect(str(DUCKDB_FILE), read_only=True)


def run_query(sql, params=None):
    """Exécute une requête et renvoie un DataFrame.

    Un curseur par requête : Streamlit exécute chaque session dans son propre thread.
    """
    with get_connection(db_version()).cursor() as cur:
        return cur.execute(sql, params).df()


def build_where(filters):
    """Construit la clause WHERE paramétrée à partir des filtres de la sidebar.

    Les listes vides pour années/types/unités excluent tout (comme un isin([])),
    tandis que régions/départements/familles ne filtrent que si renseignés.
    """
    years, indicateurs, unites, regions, deps, familles = filters
    clauses = [
        "list_contains($years, annee)",
        "list_contains($indicateurs, indicateur)",
        "list_contains($unites, unite_de_compte)",
    ]
    params = {"years": list(years), "indicateurs": list(indicateurs), "unites": list(unites)}
    if regions:
        clauses.append("list_contains($regions, LIB_REGION)")
        params["regions"] = list(regions)
    if deps:
        clauses.append("list_contains($deps, COD_DPT)")
        params["deps"] = list(deps)
    if familles:
        clauses.append("list_contains($familles, famille)")
        params["familles"] = list(familles)
    return " AND ".join(clauses), params


# ============================================================================
# FONCTIONS DE CHARGEMENT AVEC CACHE
# ============================================================================

@st.cache_data(ttl="1d", show_spinner=False)  # données statiques
def load_departements_geojson():
    """Charge les contours des départements, simplifiés pour alléger la carte"""
    gdf = gpd.read_file(DEPARTEMENTS_GEOJSON)
    gdf['geometry'] = gdf['geometry'].simplify(0.005, preserve_topology=True)
    gdf['code'] = gdf['code'].astype(str).str.zfill(2)
    return gdf


@st.cache_data(ttl="1d", show_spinner=False)  # données statiques
def load_filter_options(version):
    """Charge les valeurs possibles des filtres (requêtes DISTINCT sur la base)"""
    def distinct(col):
        return run_query(f"SELECT DISTINCT {col} AS v FROM delinquance ORDER BY v")['v'].tolist()

    deps = run_query("""
        SELECT DISTINCT COD_DPT AS DEP, LIB_DPT, COD_REGION, LIB_REGION
        FROM delinquance ORDER BY DEP
    """)
    df_familles = run_query("SELECT famille, indicateur FROM familles ORDER BY famille, indicateur")
    familles = df_familles.groupby('famille')['indicateur'].apply(list).to_dict()
    df_unites = run_query("SELECT DISTINCT indicateur, unite_de_compte FROM delinquance")

    return {
        'unite_by_indicateur': dict(zip(df_unites['indicateur'], df_unites['unite_de_compte'])),
        'years': distinct('annee'),
        'unites': distinct('unite_de_compte'),
        'indicateurs': distinct('indicateur'),
        'familles': distinct('famille'),
        'regions': distinct('LIB_REGION'),
        'deps': deps,
        'familles_mapping': familles,
    }


@st.cache_data(ttl="1h", max_entries=200, show_spinner=False)
def load_aggregates(filters, version):
    """Agrégat de base pour tous les graphiques : année × type × département.

    - Les arrondissements de Paris, Lyon et Marseille sont exclus (déjà comptés
      dans la commune entière).
    - Les communes sous secret statistique (ndiff) sont comptées avec la valeur
      moyenne fournie par le SSMSI (complement_info_nombre) : les totaux obtenus
      reproduisent ceux de la base départementale officielle.
    - Le dénominateur (population, ou logements pour les cambriolages) est conservé
      pour recalculer un taux pour 1000 exact à n'importe quel niveau d'agrégation.
    """
    where, params = build_where(filters)
    return run_query(f"""
        SELECT annee, indicateur, famille,
               COD_DPT AS DEP, LIB_DPT, COD_REGION, LIB_REGION,
               coalesce(sum(coalesce(nombre, complement_info_nombre)), 0) AS nombre,
               coalesce(sum(nombre), 0) AS nombre_diffuse,
               sum(CASE WHEN indicateur = 'Cambriolages de logement' THEN insee_log
                        ELSE insee_pop END) AS denominateur,
               count(*) AS nb_lignes,
               count(*) FILTER (WHERE est_diffuse = 'ndiff') AS nb_non_diffusees
        FROM delinquance
        WHERE {where} AND NOT est_arrondissement
        GROUP BY ALL
    """, params)


@st.cache_data(ttl="1h", max_entries=200, show_spinner=False)
def load_top_rows(filters, version, limit=100):
    """Les lignes détaillées les plus importantes (par nombre) avec le nom de commune"""
    where, params = build_where(filters)
    return run_query(f"""
        SELECT d.annee, d.COD_DPT AS DEP, d.LIB_DPT, c.nom_commune, d.indicateur, d.famille,
               d.unite_de_compte, d.nombre, d.taux_pour_mille
        FROM delinquance d
        LEFT JOIN communes c USING (CODGEO_2026)
        WHERE {where}
        ORDER BY d.nombre DESC NULLS LAST
        LIMIT {int(limit)}
    """, params)


def export_csv(filters):
    """Génère le CSV de toutes les lignes filtrées (appelé uniquement au clic)"""
    where, params = build_where(filters)
    df = run_query(f"""
        SELECT d.annee, d.COD_DPT AS DEP, d.LIB_DPT, c.nom_commune, d.indicateur, d.famille,
               d.unite_de_compte, d.nombre, d.taux_pour_mille
        FROM delinquance d
        LEFT JOIN communes c USING (CODGEO_2026)
        WHERE {where}
        ORDER BY d.nombre DESC NULLS LAST
    """, params)
    return df.to_csv(index=False)


def summarize(df, by):
    """Somme des nombres et taux pour 1000 par groupe, à partir de l'agrégat de base"""
    grouped = df.groupby(by)[['nombre', 'denominateur']].sum()
    grouped['taux_pour_mille'] = taux_pour_mille(grouped['nombre'], grouped['denominateur'])
    return grouped[['nombre', 'taux_pour_mille']]


def taux_pour_mille(nombre, denominateur):
    """Nombre pour 1000 habitants (ou logements) ; NaN si le dénominateur est nul"""
    return (1000 * nombre / denominateur.replace(0, float('nan'))).astype(float)


# ============================================================================
# DONNÉES COMMUNALES
# ============================================================================

def normaliser(texte):
    """Minuscules sans accents ni tirets/apostrophes, pour une recherche tolérante"""
    texte = unicodedata.normalize('NFD', str(texte).lower())
    texte = ''.join(c for c in texte if not unicodedata.combining(c))
    return ' '.join(texte.replace('-', ' ').replace("'", ' ').replace('’', ' ').split())


@st.cache_data(ttl="1d", max_entries=2, show_spinner=False)
def load_communes_index(version):
    """Index des communes (code, nom, département, dernière population) pour la recherche.

    Gardé côté serveur : seuls les résultats d'une recherche sont envoyés au navigateur.
    """
    df = run_query("""
        SELECT d.CODGEO_2026, c.nom_commune, any_value(d.COD_DPT) AS DEP, any_value(d.LIB_DPT) AS LIB_DPT,
               any_value(d.LIB_REGION) AS LIB_REGION, bool_or(d.est_arrondissement) AS est_arrondissement,
               max_by(d.insee_pop, d.annee) AS population
        FROM delinquance d
        LEFT JOIN communes c USING (CODGEO_2026)
        GROUP BY d.CODGEO_2026, c.nom_commune
    """)
    df['nom_commune'] = df['nom_commune'].fillna(df['CODGEO_2026'])
    df['cle'] = df['nom_commune'].map(normaliser)
    return df.set_index('CODGEO_2026', drop=False)


def search_communes(index, terme, limit=50):
    """Communes dont le nom contient le terme (ou dont le code commence par lui).

    Ordre : nom exact, puis nom commençant par le terme, puis population décroissante.
    """
    cle = normaliser(terme)
    masque = index['cle'].str.contains(cle, regex=False) | index['CODGEO_2026'].str.startswith(terme.strip())
    res = index[masque].copy()
    res['_exact'] = res['cle'] == cle
    res['_debut'] = res['cle'].str.startswith(cle)
    res = res.sort_values(['_exact', '_debut', 'population'], ascending=[False, False, False])
    return res.head(limit)['CODGEO_2026'].tolist()


@st.cache_data(ttl="1h", max_entries=200, show_spinner=False)
def load_commune_detail(code, years, indicateurs, version):
    """Lignes de la commune (année × type) pour les années et types sélectionnés"""
    return run_query("""
        SELECT annee, indicateur, famille, est_diffuse, nombre, taux_pour_mille,
               CASE WHEN indicateur = 'Cambriolages de logement' THEN insee_log ELSE insee_pop END AS denominateur
        FROM delinquance
        WHERE CODGEO_2026 = $code AND list_contains($years, annee) AND list_contains($indicateurs, indicateur)
        ORDER BY annee, indicateur
    """, {"code": code, "years": list(years), "indicateurs": list(indicateurs)})


@st.cache_data(ttl="1h", max_entries=200, show_spinner=False)
def load_references(dep, years, indicateurs, version):
    """Nombre et dénominateur du département et de la France par année et type.

    Même méthode que l'onglet national (arrondissements exclus, communes sous secret
    complétées) : les valeurs correspondent aux chiffres officiels.
    """
    return run_query("""
        SELECT annee, indicateur,
               CASE WHEN COD_DPT = $dep THEN 'Département' ELSE 'Autre' END AS niveau,
               sum(coalesce(nombre, complement_info_nombre)) AS nombre,
               sum(CASE WHEN indicateur = 'Cambriolages de logement' THEN insee_log ELSE insee_pop END) AS denominateur
        FROM delinquance
        WHERE list_contains($years, annee) AND list_contains($indicateurs, indicateur) AND NOT est_arrondissement
        GROUP BY ALL
    """, {"dep": dep, "years": list(years), "indicateurs": list(indicateurs)})


@st.cache_data(ttl="1h", max_entries=50, show_spinner=False)
def load_classement(filters, version):
    """Nombre et taux par commune selon les filtres de la sidebar.

    Seules les communes dont toutes les lignes sélectionnées sont diffusées sont
    classées (une commune partiellement sous secret aurait un total tronqué).
    Les arrondissements sont exclus (Paris, Lyon et Marseille comptent en commune entière).
    """
    where, params = build_where(filters)
    return run_query(f"""
        SELECT d.CODGEO_2026, c.nom_commune, any_value(d.COD_DPT) AS DEP, any_value(d.LIB_DPT) AS LIB_DPT,
               max_by(d.insee_pop, d.annee) AS population,
               sum(d.nombre) AS nombre,
               1000 * sum(d.nombre) / sum(CASE WHEN d.indicateur = 'Cambriolages de logement'
                                               THEN d.insee_log ELSE d.insee_pop END) AS taux_pour_mille
        FROM delinquance d
        LEFT JOIN communes c USING (CODGEO_2026)
        WHERE {where} AND NOT d.est_arrondissement
        GROUP BY d.CODGEO_2026, c.nom_commune
        HAVING count(d.nombre) = count(*)
    """, params)


# ============================================================================
# GRAPHIQUES (Altair)
# ============================================================================

def line_chart(df, y, y_title, color=None, color_title='Type'):
    """Courbe par année, éventuellement une courbe par série"""
    encoding = {
        'x': alt.X('annee:O', title='Année'),
        'y': alt.Y(f'{y}:Q', title=y_title),
        'tooltip': [alt.Tooltip('annee:O', title='Année'),
                    alt.Tooltip(f'{y}:Q', title=y_title, format=',.2f')],
    }
    if color:
        encoding['color'] = alt.Color(f'{color}:N', title=None, legend=alt.Legend(orient='bottom', columns=1))
        encoding['tooltip'].insert(1, alt.Tooltip(f'{color}:N', title=color_title))
    return alt.Chart(df).mark_line(point=True).encode(**encoding).properties(height=CHART_HEIGHT)


def horizontal_bar_chart(df, x, y, x_title, y_title, height=CHART_HEIGHT):
    """Barres horizontales triées par valeur décroissante"""
    return alt.Chart(df).mark_bar().encode(
        x=alt.X(f'{x}:Q', title=x_title),
        y=alt.Y(f'{y}:N', title=y_title, sort='-x'),
        tooltip=[alt.Tooltip(f'{y}:N', title=y_title), alt.Tooltip(f'{x}:Q', title=x_title, format=',.0f')],
    ).properties(height=height)


def create_choropleth_map(agg_df, gdf_depts, nombre_label):
    """Crée une carte choroplèthe des départements avec régions"""
    dept_region_stats = agg_df.groupby(['DEP', 'LIB_REGION'], as_index=False)['nombre'].sum()

    # Fusionner avec les contours géographiques
    merged_gdf = gdf_depts.merge(dept_region_stats, left_on='code', right_on='DEP', how='left')
    merged_gdf['nombre'] = merged_gdf['nombre'].fillna(0)
    merged_gdf['region'] = merged_gdf['LIB_REGION'].fillna('Inconnue')
    merged_gdf = merged_gdf[['code', 'nom', 'region', 'nombre', 'geometry']]

    # Données passées en GeoJSON pur (Streamlit ne sait pas convertir une colonne geometry)
    features = json.loads(merged_gdf.to_json())['features']

    return alt.Chart(alt.Data(values=features)).mark_geoshape(stroke='white', strokeWidth=0.5).encode(
        color=alt.Color('properties.nombre:Q', title=nombre_label,
                        scale=alt.Scale(scheme='viridis')),
        tooltip=[
            alt.Tooltip('properties.nom:N', title='Département'),
            alt.Tooltip('properties.region:N', title='Région'),
            alt.Tooltip('properties.nombre:Q', title=nombre_label, format=',.0f'),
        ],
    ).project(type='conicConformal').properties(height=600)


# Charger les métadonnées (requêtes légères, mises en cache)
with st.spinner("Chargement des données depuis DuckDB..."):
    options = load_filter_options(db_version())
    gdf_depts = load_departements_geojson()

familles = options['familles_mapping']
indicateur_to_famille = {indic: famille for famille, indics in familles.items() for indic in indics}
df_deps = options['deps']
# Mapping DEP -> "Département (Région)"
dep_mapping = dict(zip(df_deps['DEP'], df_deps['LIB_DPT'] + ' (' + df_deps['LIB_REGION'] + ')'))

# ============================================================================
# SIDEBAR : FILTRES
# ============================================================================

with st.sidebar:
    st.header("Filtres", icon=":material/filter_list:")

    selected_years = st.multiselect(
        "Années",
        options=options['years'],
        default=options['years'],
        key='years'
    )

    def indicateurs_de(unite):
        return [indic for indic in options['indicateurs'] if options['unite_by_indicateur'].get(indic) == unite]

    def on_unite_change():
        # Les types et familles choisis n'existent pas dans la nouvelle unité : on repart des valeurs par défaut
        st.session_state['indicateurs'] = indicateurs_de(st.session_state['unite'])[:3]
        st.session_state['familles'] = []

    # Une seule unité de compte : elle détermine les familles et types proposés
    selected_unite = st.segmented_control(
        "Unité de compte",
        options=[u for u in UNITE_LABELS if u in options['unites']],
        default=UNITE_DEFAUT,
        required=True,
        key='unite',
        on_change=on_unite_change,
        help="Chaque type de délinquance a sa propre unité de compte (victime, infraction, "
             "véhicule…). Additionner des unités différentes n'a pas de sens."
    )
    indicateurs_unite = indicateurs_de(selected_unite)

    # Valeurs initiales des widgets modifiés par le callback (pas de default= en parallèle)
    st.session_state.setdefault('familles', [])
    st.session_state.setdefault('indicateurs', indicateurs_unite[:3])

    selected_regions = st.multiselect(
        "Régions",
        options=options['regions'],
        default=[],
        placeholder="Toutes les régions",
        key='regions'
    )

    # Départements limités aux régions sélectionnées
    if selected_regions:
        available_deps = df_deps.loc[df_deps['LIB_REGION'].isin(selected_regions), 'DEP'].tolist()
    else:
        available_deps = df_deps['DEP'].tolist()
    dep_options = [f"{dep} - {dep_mapping.get(dep, dep)}" for dep in available_deps]

    selected_deps_display = st.multiselect(
        "Départements",
        options=dep_options,
        default=dep_options[:5],
        placeholder="Tous les départements",
        key='departements_display'
    )
    selected_deps_codes = [dep.split(' - ')[0] for dep in selected_deps_display]

    # Familles ayant au moins un type dans l'unité choisie
    familles_unite = [f for f in options['familles']
                      if any(indic in indicateurs_unite for indic in familles.get(f, []))]
    selected_familles = st.pills(
        "Familles de délinquance",
        options=familles_unite,
        selection_mode="multi",
        key='familles'
    )
    selected_familles = [f for f in selected_familles if f in familles_unite]

    # Types disponibles en fonction de l'unité et des familles sélectionnées
    if selected_familles:
        available_indicateurs = [indic for indic in indicateurs_unite
                                 if indicateur_to_famille.get(indic) in selected_familles]
    else:
        available_indicateurs = indicateurs_unite

    selected_indicateurs = st.multiselect(
        "Types de délinquance",
        options=available_indicateurs,
        key='indicateurs'
    )

    # Synchronisation inverse : types → familles
    if selected_indicateurs and not selected_familles:
        auto_familles = {indicateur_to_famille[indic] for indic in selected_indicateurs
                         if indic in indicateur_to_famille}
        if auto_familles:
            selected_familles = sorted(auto_familles)
            st.caption(f":material/check: Familles déduites des types : {', '.join(selected_familles)}")

    # Détection des incohérences types / familles
    if selected_familles and selected_indicateurs:
        invalid_types = [indic for indic in selected_indicateurs
                         if indicateur_to_famille.get(indic, "") not in selected_familles]
        if invalid_types:
            st.warning(
                f"Types incompatibles : {', '.join(invalid_types[:3])}{'...' if len(invalid_types) > 3 else ''}. "
                f"Désélectionnés automatiquement.",
                icon=":material/warning:"
            )
            selected_indicateurs = [t for t in selected_indicateurs if t not in invalid_types]

    # Résumé des filtres actifs
    active_filters = [f"unité « {selected_unite} »"]
    if selected_years and len(selected_years) < len(options['years']):
        active_filters.append(f"{len(selected_years)} années")
    if selected_regions:
        active_filters.append(f"{len(selected_regions)} régions")
    if selected_deps_codes:
        active_filters.append(f"{len(selected_deps_codes)} départements")
    if selected_familles:
        active_filters.append(f"{len(selected_familles)} familles")
    if selected_indicateurs:
        active_filters.append(f"{len(selected_indicateurs)} types")

    st.caption(f":material/tune: Filtres actifs : {', '.join(active_filters)}")

# Libellé de l'unité pour les titres et axes ("Nombre de victimes"...)
unite_label = UNITE_LABELS.get(selected_unite, selected_unite.lower())
de_unite = ("d'" if unite_label[0] in "aeiouyéèh" else "de ") + unite_label  # "d'infractions", "de victimes"
nombre_label = f"Nombre {de_unite}"

# Base du taux : 1 000 logements pour les cambriolages, 1 000 habitants sinon
cambriolages = [i for i in selected_indicateurs if i == 'Cambriolages de logement']
if cambriolages and len(cambriolages) == len(selected_indicateurs):
    taux_label = "pour 1000 logements"
elif cambriolages:
    taux_label = "pour 1000 habitants ou logements"
else:
    taux_label = "pour 1000 habitants"


# Filtres sous forme hashable (clé de cache des requêtes)
filters = (
    tuple(selected_years),
    tuple(selected_indicateurs),
    (selected_unite,),
    tuple(selected_regions),
    tuple(selected_deps_codes),
    tuple(selected_familles),
)

# ============================================================================
# CONTENU PRINCIPAL
# ============================================================================

st.title("Délinquance en France", icon=":material/analytics:")

# Onglets dynamiques : seul l'onglet affiché est calculé
tab_national, tab_communal = st.tabs(
    [":material/public: National/régional", ":material/location_city: Communal"],
    on_change="rerun",
    key='onglet'
)

if tab_national.open:
    with tab_national:
        agg_df = load_aggregates(filters, db_version())
        year_summary = summarize(agg_df, 'annee').reset_index()

        # Indicateurs clés avec mini-courbes par année
        total = agg_df['nombre'].sum()
        avg_per_year = year_summary['nombre'].mean() if len(selected_years) > 0 else None
        denominateur = agg_df['denominateur'].sum()
        avg_taux = 1000 * total / denominateur if denominateur else None

        with st.container(horizontal=True):
            st.metric(
                f"{nombre_label} (total)", f"{total:,.0f}",
                chart_data=year_summary['nombre'], border=True
            )
            st.metric(
                f"{nombre_label} par année (moyenne)",
                f"{avg_per_year:,.0f}" if pd.notna(avg_per_year) else "-",
                chart_data=year_summary['nombre'], chart_type='bar', border=True
            )
            st.metric(
                f"Taux moyen ({taux_label})", f"{avg_taux:.2f}" if avg_taux is not None else "-",
                chart_data=year_summary['taux_pour_mille'].fillna(0), border=True,
                help="Nombre rapporté à la population (ou aux logements pour les cambriolages), "
                     "en moyenne par type de délinquance et par année"
            )

        # Mises en garde issues de la documentation SSMSI
        nb_lignes = agg_df['nb_lignes'].sum()
        if nb_lignes and total and agg_df['nb_non_diffusees'].sum():
            part_ndiff = agg_df['nb_non_diffusees'].sum() / nb_lignes
            part_estimee = 1 - agg_df['nombre_diffuse'].sum() / total
            st.caption(
                f":material/visibility_off: {part_ndiff:.0%} des lignes communales sont sous secret statistique "
                "(5 faits ou moins sur 3 années successives). Leur valeur est complétée par la moyenne "
                f"départementale publiée par le SSMSI, soit {part_estimee:.0%} du total : "
                "les totaux départementaux correspondent ainsi aux chiffres officiels."
            )
        if selected_unite == 'Mis en cause':
            st.caption(
                ":material/info: Un même mis en cause peut être compté dans plusieurs communes : "
                "les totaux obtenus par addition des communes sont légèrement surestimés "
                "(environ +0,3 % par rapport à la base départementale officielle)."
            )
        if 'Escroqueries et fraudes aux moyens de paiement' in selected_indicateurs:
            st.caption(
                ":material/info: Les victimes d'escroqueries sont comptées dans leur commune de résidence, "
                "et non dans la commune des faits."
            )
        if taux_label == "pour 1000 habitants ou logements":
            st.caption(
                ":material/info: Le taux des cambriolages est calculé pour 1000 logements, celui des autres "
                "types pour 1000 habitants : le taux moyen mélange ces deux bases."
            )

        col1, col2 = st.columns(2)

        with col1:
            with st.container(border=True):
                st.subheader("Top 5 types de délinquance", icon=":material/bar_chart:")
                top_df = (agg_df.groupby('indicateur', as_index=False)['nombre'].sum()
                          .nlargest(5, 'nombre'))
                st.altair_chart(
                    horizontal_bar_chart(top_df, 'nombre', 'indicateur', nombre_label, None, height=300),
                    alt=f"Top 5 des types de délinquance par nombre {de_unite}"
                )

            with st.container(border=True):
                st.subheader("Répartition par famille", icon=":material/donut_large:")
                famille_df = agg_df.groupby('famille', as_index=False)['nombre'].sum()
                fig_famille = alt.Chart(famille_df).mark_arc(innerRadius=60).encode(
                    theta=alt.Theta('nombre:Q'),
                    color=alt.Color('famille:N', title='Famille'),
                    tooltip=[alt.Tooltip('famille:N', title='Famille'),
                             alt.Tooltip('nombre:Q', title=nombre_label, format=',.0f')],
                ).properties(height=300)
                st.altair_chart(fig_famille, alt=f"Répartition des {unite_label} par famille de délinquance")

            with st.container(border=True):
                st.subheader("Statistiques par année", icon=":material/table_chart:")
                st.dataframe(
                    year_summary,
                    hide_index=True,
                    column_config={
                        'annee': st.column_config.NumberColumn("Année", format="%d"),
                        'nombre': st.column_config.NumberColumn(nombre_label, format="localized"),
                        'taux_pour_mille': st.column_config.NumberColumn(f"Taux moyen ({taux_label})", format="%.2f"),
                    },
                    alt="Total et taux moyen par année"
                )

        with col2:
            with st.container(border=True):
                st.subheader("Évolution temporelle", icon=":material/show_chart:")
                if len(selected_years) > 0:
                    evolution_df = agg_df.groupby(['annee', 'indicateur'], as_index=False)['nombre'].sum()
                    st.altair_chart(
                        line_chart(evolution_df, 'nombre', nombre_label,
                                   color='indicateur' if len(selected_indicateurs) > 1 else None),
                        alt=f"Évolution du nombre {de_unite} par type de délinquance"
                    )

            with st.container(border=True):
                st.subheader("Carte par département", icon=":material/map:")
                st.altair_chart(
                    create_choropleth_map(agg_df, gdf_depts, nombre_label),
                    alt=f"Carte de France métropolitaine du nombre {de_unite} par département"
                )
                st.caption("Les départements d'outre-mer ne figurent pas sur la carte.")

        st.header("Analyses avancées", icon=":material/query_stats:")

        col3, col4 = st.columns(2)

        with col3:
            with st.container(border=True):
                st.subheader(f"Départements par nombre {de_unite}", icon=":material/leaderboard:")
                if len(selected_deps_codes) > 0:
                    dept_taux = summarize(agg_df, 'DEP').reset_index()
                    dept_taux['nom'] = dept_taux['DEP'].map(lambda x: f"{x} - {dep_mapping.get(x, x)}")
                    st.altair_chart(
                        horizontal_bar_chart(dept_taux, 'nombre', 'nom', nombre_label, None),
                        alt=f"Nombre {de_unite} par département sélectionné"
                    )
                else:
                    st.caption("Sélectionner des départements pour afficher ce graphique.")

        with col4:
            with st.container(border=True):
                st.subheader(f"Évolution du taux ({taux_label})", icon=":material/trending_up:")
                if len(selected_years) > 0:
                    st.altair_chart(
                        line_chart(year_summary, 'taux_pour_mille', f"Taux {taux_label}"),
                        alt="Évolution du taux moyen de délinquance par année"
                    )
                    st.altair_chart(
                        line_chart(year_summary, 'nombre', nombre_label),
                        alt=f"Évolution du nombre {de_unite} par année"
                    )

        # Matrice famille × type
        if len(selected_indicateurs) > 0 and len(selected_familles) > 0 and not agg_df.empty:
            st.header("Analyse détaillée par type et famille", icon=":material/grid_on:")
            with st.container(border=True):
                pivot_df = agg_df.groupby(['famille', 'indicateur'], as_index=False)['nombre'].sum()
                fig_heatmap = alt.Chart(pivot_df).mark_rect().encode(
                    x=alt.X('indicateur:N', title='Type de délinquance'),
                    y=alt.Y('famille:N', title='Famille'),
                    color=alt.Color('nombre:Q', title=nombre_label, scale=alt.Scale(scheme='viridis')),
                    tooltip=[alt.Tooltip('famille:N', title='Famille'),
                             alt.Tooltip('indicateur:N', title='Type'),
                             alt.Tooltip('nombre:Q', title=nombre_label, format=',.0f')],
                )
                st.altair_chart(fig_heatmap, alt=f"Nombre {de_unite} par famille et type de délinquance")

        # Tableau de données
        st.header("Données filtrées", icon=":material/table_rows:")
        with st.container(border=True):
            st.caption(f"Les 100 lignes ayant le plus grand nombre {de_unite}.")
            display_df = load_top_rows(filters, db_version())
            st.dataframe(
                display_df,
                height=300,
                hide_index=True,
                column_config={
                    'annee': st.column_config.NumberColumn("Année", format="%d"),
                    'DEP': "Dép.",
                    'LIB_DPT': "Département",
                    'nom_commune': "Commune",
                    'indicateur': "Type",
                    'famille': "Famille",
                    'unite_de_compte': "Unité de compte",
                    'nombre': st.column_config.NumberColumn(nombre_label, format="localized"),
                    'taux_pour_mille': st.column_config.NumberColumn("Taux ‰", format="%.2f"),
                },
                alt="Lignes de données les plus importantes selon les filtres"
            )

            # CSV généré uniquement au clic
            st.download_button(
                label="Télécharger toutes les données filtrées (CSV)",
                data=lambda: export_csv(filters),
                file_name="donnees_delinquance_filtrees.csv",
                mime="text/csv",
                icon=":material/download:",
                width="stretch"
            )

        st.caption("Données : délinquance en France (2016-2025) | Source : data.gouv.fr", text_alignment="center")

def choisir_commune_recherche():
    if st.session_state.get('commune_choix'):
        st.session_state['commune'] = st.session_state['commune_choix']


def choisir_commune_classement():
    lignes = st.session_state['classement'].selection.rows
    codes = st.session_state.get('classement_codes', [])
    if lignes and lignes[0] < len(codes):
        st.session_state['commune'] = codes[lignes[0]]
        st.toast("Fiche de la commune affichée en haut de l'onglet", icon=":material/arrow_upward:")


if tab_communal.open:
    with tab_communal:
        index_communes = load_communes_index(db_version())
        st.session_state.setdefault('commune', None)

        # --------------------------------------------------------------------
        # Recherche d'une commune
        # --------------------------------------------------------------------
        with st.container(horizontal=True, vertical_alignment="bottom"):
            terme = st.text_input(
                "Rechercher une commune",
                key='commune_recherche',
                type="search",
                live="300ms",
                icon=":material/search:",
                placeholder="Nom ou code INSEE, par exemple Lyon ou 69123"
            )
            if len(terme.strip()) >= 2:
                resultats = search_communes(index_communes, terme)
                if resultats:
                    st.selectbox(
                        "Résultats",
                        options=resultats,
                        index=None,
                        format_func=lambda c: (f"{index_communes.at[c, 'nom_commune']} "
                                               f"({index_communes.at[c, 'DEP']} - {index_communes.at[c, 'LIB_DPT']})"),
                        placeholder=f"{len(resultats)} résultat(s) : choisir une commune",
                        key='commune_choix',
                        on_change=choisir_commune_recherche
                    )
                else:
                    st.caption("Aucune commune trouvée.")

        # --------------------------------------------------------------------
        # Fiche de la commune sélectionnée
        # --------------------------------------------------------------------
        code = st.session_state['commune']
        if code not in index_communes.index:
            st.caption(":material/info: Rechercher une commune ci-dessus, ou cliquer sur une ligne "
                       "du classement ci-dessous pour afficher sa fiche.")
        else:
            info = index_communes.loc[code]
            st.header(info['nom_commune'], icon=":material/location_city:")
            population = f"{info['population']:,.0f} habitants".replace(',', ' ') if pd.notna(info['population']) else "population inconnue"
            st.caption(f"{info['DEP']} - {info['LIB_DPT']} · {info['LIB_REGION']} · {population} · code INSEE {code}"
                       + (" · arrondissement municipal" if info['est_arrondissement'] else ""))

            if not selected_years or not selected_indicateurs:
                st.info("Sélectionner au moins une année et un type de délinquance dans la barre latérale.",
                        icon=":material/filter_list:")
            else:
                detail = load_commune_detail(code, tuple(selected_years), tuple(selected_indicateurs), db_version())
                refs = load_references(info['DEP'], tuple(selected_years), tuple(selected_indicateurs), db_version())

                diffuse = detail[detail['est_diffuse'] == 'diff']
                nb_secret = len(detail) - len(diffuse)

                if diffuse.empty:
                    st.info(
                        "Les données de cette commune ne sont pas publiées pour la sélection : moins de 6 faits "
                        "enregistrés sur 3 années successives (secret statistique du SSMSI).",
                        title="Données sous secret statistique",
                        icon=":material/visibility_off:"
                    )
                else:
                    # Comparaison sur le même panier (années × types diffusés pour la commune)
                    panier = set(zip(diffuse['annee'], diffuse['indicateur']))
                    refs = refs[[k in panier for k in zip(refs['annee'], refs['indicateur'])]]
                    series = {
                        'Commune': diffuse.groupby('annee')[['nombre', 'denominateur']].sum(),
                        'Département': refs[refs['niveau'] == 'Département'].groupby('annee')[['nombre', 'denominateur']].sum(),
                        'France': refs.groupby('annee')[['nombre', 'denominateur']].sum(),
                    }
                    taux = {niveau: 1000 * df['nombre'].sum() / df['denominateur'].sum()
                            for niveau, df in series.items()}

                    commune_col, dep_col, fr_col = st.columns(3)
                    commune_col.metric(
                        f"Taux de la commune ({taux_label})", f"{taux['Commune']:.2f}",
                        delta=round(taux['Commune'] - taux['Département'], 2), delta_color="inverse",
                        delta_description="vs département", border=True, height="stretch",
                        help=f"{nombre_label} : {diffuse['nombre'].sum():,.0f}".replace(',', ' ')
                    )
                    dep_col.metric(
                        f"Taux du département ({taux_label})", f"{taux['Département']:.2f}",
                        delta=round(taux['Département'] - taux['France'], 2), delta_color="inverse",
                        delta_description="vs France", border=True, height="stretch"
                    )
                    fr_col.metric(
                        f"Taux France ({taux_label})", f"{taux['France']:.2f}",
                        border=True, height="stretch"
                    )
                    if nb_secret:
                        st.caption(
                            f":material/visibility_off: {nb_secret} combinaison(s) année × type sont sous secret "
                            "statistique pour cette commune : elles sont exclues, et le département et la France "
                            "sont comparés sur les mêmes années et types."
                        )
                    st.caption(":material/info: Les taux des petites communes varient fortement d'une année "
                               "à l'autre : quelques faits de plus ou de moins suffisent à les modifier.")

                    col_taux, col_nombre = st.columns(2)
                    with col_taux:
                        with st.container(border=True):
                            st.subheader("Taux par année", icon=":material/compare_arrows:")
                            evolution_taux = pd.concat([
                                df.assign(niveau=niveau, taux_pour_mille=taux_pour_mille(df['nombre'], df['denominateur']))
                                for niveau, df in series.items()
                            ]).reset_index()
                            st.altair_chart(
                                line_chart(evolution_taux, 'taux_pour_mille', f"Taux {taux_label}",
                                           color='niveau', color_title='Niveau'),
                                alt=f"Taux de {info['nom_commune']} comparé au département et à la France par année"
                            )
                    with col_nombre:
                        with st.container(border=True):
                            st.subheader(f"{nombre_label} par type", icon=":material/show_chart:")
                            st.altair_chart(
                                line_chart(diffuse, 'nombre', nombre_label, color='indicateur'),
                                alt=f"{nombre_label} à {info['nom_commune']} par type et par année"
                            )

                with st.container(border=True):
                    st.subheader("Détail par année et par type", icon=":material/table_rows:")
                    st.dataframe(
                        detail.drop(columns=['denominateur']).assign(
                            est_diffuse=detail['est_diffuse'].map({'diff': 'Diffusé', 'ndiff': 'Secret statistique'})
                        ),
                        hide_index=True,
                        column_config={
                            'annee': st.column_config.NumberColumn("Année", format="%d"),
                            'indicateur': "Type",
                            'famille': "Famille",
                            'est_diffuse': "Diffusion",
                            'nombre': st.column_config.NumberColumn(nombre_label, format="localized"),
                            'taux_pour_mille': st.column_config.NumberColumn(f"Taux {taux_label}", format="%.2f"),
                        },
                        alt=f"Données détaillées de {info['nom_commune']} par année et par type"
                    )

        # --------------------------------------------------------------------
        # Classement des communes
        # --------------------------------------------------------------------
        st.header("Classement des communes", icon=":material/leaderboard:")
        st.caption("Selon les filtres de la barre latérale (années, unité, types, régions, départements). "
                   "Cliquer sur une ligne pour afficher la fiche de la commune.")

        if not selected_years or not selected_indicateurs:
            st.info("Sélectionner au moins une année et un type de délinquance dans la barre latérale.",
                    icon=":material/filter_list:")
        else:
            with st.container(horizontal=True, vertical_alignment="bottom"):
                critere = st.segmented_control(
                    "Classer par", options=["Taux", "Nombre"], default="Taux",
                    required=True, key='classement_critere'
                )
                population_min = st.number_input(
                    "Population minimale", min_value=0, value=10000, step=1000, key='population_min',
                    help="Les taux des petites communes sont très volatils : un seuil évite de classer "
                         "en tête des communes de quelques habitants."
                )

            classement = load_classement(filters, db_version())
            colonne_tri = 'taux_pour_mille' if critere == "Taux" else 'nombre'
            classement = (classement[classement['population'].fillna(0) >= (population_min or 0)]
                          .sort_values(colonne_tri, ascending=False)
                          .head(50)
                          .reset_index(drop=True))
            classement.insert(0, 'rang', classement.index + 1)
            st.session_state['classement_codes'] = classement['CODGEO_2026'].tolist()

            with st.container(border=True):
                st.dataframe(
                    classement.drop(columns=['CODGEO_2026']),
                    key='classement',
                    on_select=choisir_commune_classement,
                    selection_mode='single-row',
                    hide_index=True,
                    column_config={
                        'rang': st.column_config.NumberColumn("Rang", format="%d"),
                        'nom_commune': "Commune",
                        'DEP': "Dép.",
                        'LIB_DPT': "Département",
                        'population': st.column_config.NumberColumn("Population", format="localized"),
                        'nombre': st.column_config.NumberColumn(nombre_label, format="localized"),
                        'taux_pour_mille': st.column_config.NumberColumn(f"Taux {taux_label}", format="%.2f"),
                    },
                    alt=f"Les 50 communes au plus fort {'taux' if critere == 'Taux' else 'nombre'} selon les filtres"
                )
                st.caption(f"{len(classement)} communes affichées (50 au maximum). Seules les communes dont "
                           "toutes les données sélectionnées sont publiées sont classées ; Paris, Lyon et "
                           "Marseille sont classées en commune entière.")
