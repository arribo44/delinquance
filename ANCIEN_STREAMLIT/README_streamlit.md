# Dashboard Délinquance France

Un dashboard interactif Streamlit + DuckDB pour analyser les données de délinquance en France de 2016 à 2025.

## Fonctionnalités

- **Filtres interactifs** dans le sidebar :
  - Sélection des années (2016-2025)
  - Sélection des départements (avec noms complets)
  - (onglet Communal) recherche d'une commune par nom ou code INSEE
  - Sélection des types de délinquance
  - Sélection des familles de délinquance
  - Choix d'une unité de compte (victime, infraction, véhicule, mis en cause, victime entendue) :
    chaque type de délinquance a sa propre unité, une seule est affichée à la fois
    (cf. documentation SSMSI : additionner des unités différentes n'a pas de sens)

- **Tableau de bord principal** :
  - Métriques clés : nombre total, moyenne par année, taux moyen
  - Top 5 des types de délinquance
  - Répartition par famille (camembert)
  - Évolution temporelle (courbe)
  - Carte choroplèthe par département

- **Onglet Communal** :
  - Recherche d'une commune (nom sans tenir compte des accents, ou code INSEE)
  - Fiche commune : taux comparé au département et à la France (sur les mêmes années et types),
    évolution par année, nombre par type, détail avec le statut de diffusion
  - Classement des 50 communes au plus fort taux ou nombre, selon les filtres et une population
    minimale ; un clic sur une ligne ouvre la fiche de la commune

- **Analyses avancées** :
  - Taux par département
  - Évolution du taux pour 1000 habitants
  - Matrice de chaleur Famille × Type

- **Export des données** :
  - Téléchargement CSV des données filtrées

## Structure des données

### Fichiers source
- `DATAS/delinquance_20260605.parquet` : Données principales de délinquance
- `DATAS/v_commune_2025.csv` : Référentiel des communes (codes → noms)
- `DATAS/departements_france.geojson` : Contours géographiques des départements
- `DATAS/v_departement_2026.csv`, `DATAS/v_region_2026.csv` : Référentiels INSEE des départements et régions

### Base DuckDB
Le dashboard interroge la base `DATAS/DUCKDB/delinquance.duckdb`, générée par :
```bash
.venv/bin/python DATAS/create_duckdb.py
```
Elle contient les tables `delinquance` (données enrichies du département, de la région
et de la famille), `communes` (noms des communes) et `familles` (type → famille).
Les filtres et agrégations sont exécutés en SQL par DuckDB : seuls des résultats
agrégés sont chargés en mémoire par le dashboard.

### Familles de délinquance
- Violences
- Vols
- Stupéfiants
- Destructions
- Fraudes
- Autres

## Installation

### Prérequis
- Python 3.8+
- pip

### Environnement virtuel
```bash
# Créer un environnement virtuel
python -m venv .venv

# Activer l'environnement
source .venv/bin/activate  # Linux/Mac
# .venv\Scripts\activate  # Windows

# Installer les dépendances
pip install -r requirements.txt
```

### Téléchargement des données
Les données doivent être placées dans le dossier `DATAS/` :
- Télécharger `delinquance_20260605.parquet` depuis Data.gouv.fr
- Le fichier `v_commune_2025.csv` est déjà présent
- Le fichier `departements_france.geojson` sera généré automatiquement
- Créer ensuite la base DuckDB : `.venv/bin/python DATAS/create_duckdb.py`

## Utilisation

### Lancer le dashboard
```bash
# Avec le script
./run_dashboard.sh

# Ou directement
.venv/bin/streamlit run dashboard.py
```

Le dashboard sera accessible à l'adresse : http://localhost:8501

### Commandes utiles
```bash
# Lancer sur un autre port
streamlit run dashboard.py --server.port 8080

# Lancer en mode production (accès externe)
streamlit run dashboard.py --server.address 0.0.0.0 --server.port 8501
```

## Explorateur de la base DuckDB

Une page web indépendante du dashboard permet de parcourir toutes les tables et vues
de la base (`delinquance_communes` par défaut, qui ajoute le nom de commune) :

```bash
./run_explorateur.sh            # http://127.0.0.1:8502
./run_explorateur.sh --host 0.0.0.0 --port 8080
```

- Clic sur un en-tête : tri croissant / décroissant / aucun ; Maj+clic : tri secondaire
- Filtres sous chaque en-tête, cumulables :
  - liste déroulante pour les colonnes à moins de 200 valeurs distinctes ; les listes
    sont croisées (seules les valeurs compatibles avec les autres filtres sont proposées,
    avec leurs effectifs)
  - min / max pour les colonnes numériques
  - « contient » pour les colonnes texte (insensible à la casse)
- Pagination côté serveur (50 à 1000 lignes par page) et choix des colonnes affichées

Les filtres, tris et la pagination sont exécutés en SQL par DuckDB (base ouverte en lecture seule).

## Dépendances

- streamlit >= 1.66.0
- duckdb >= 1.5.0
- pandas >= 3.0.0
- pyarrow >= 26.0.0
- altair >= 6.0.0
- geopandas >= 1.2.0
- shapely >= 2.2.0

## Notes

- Les données couvrent la période 2016-2025
- Les filtres sont cumulatifs (AND logique)
- La carte choroplèthe utilise les contours officiels des départements français
- Les noms des communes sont obtenus à partir du référentiel INSEE
- Le cache des données permet des interactions fluides
- Méthode de calcul des totaux du dashboard (validée contre la base départementale officielle) :
  - les arrondissements de Paris, Lyon et Marseille sont exclus, car ces villes figurent aussi
    en commune entière (sinon leurs faits seraient comptés deux fois) ;
  - les communes sous secret statistique (`est_diffuse = 'ndiff'`) sont complétées par
    `complement_info_nombre` (moyenne publiée par le SSMSI) ;
  - le taux est recalculé : nombre / population (ou logements pour les cambriolages) × 1000.
  Les nombres et taux départementaux obtenus sont identiques aux chiffres officiels, sauf pour
  les « mis en cause » (environ +0,3 %, une personne pouvant être comptée dans plusieurs communes).

## Auteur

Créé avec Streamlit, DuckDB, Altair et GeoPandas.
Données : Data.gouv.fr

## License

MIT
