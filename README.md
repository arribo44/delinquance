# Tableau de bord de la délinquance en France

Application **Django** qui interroge une base **DuckDB** (lecture seule) construite à partir des
[bases statistiques de la délinquance enregistrée](https://www.data.gouv.fr/datasets/621df2954fa5a3b5a023e23c/)
publiées par le SSMSI sur data.gouv.fr (2016-2025).

La version Streamlit précédente est archivée dans `ANCIEN_STREAMLIT/`.

![Vue nationale](docs/captures/national.png)

## Aperçu

### Vue nationale / régionale

Indicateurs clés avec leur tendance, top 5 des types, évolution par type, filtres (années, unité de
compte, régions, départements, familles, types) dans la colonne de gauche.

**Par département** : carte de la France métropolitaine, classement des départements et tableau de
l'outre-mer, en taux pour 1000 habitants ou en nombre.

![Carte et classement des départements](docs/captures/carte.png)

### Communes

Recherche d'une commune (sans accents ou par code INSEE) et classement des communes.

![Recherche et classement des communes](docs/captures/communes.png)

Fiche commune : taux comparé au département, à la France et aux communes de taille comparable.

![Fiche commune (Nantes)](docs/captures/commune.png)

### Sources et téléchargements

![Sources et téléchargements](docs/captures/sources.png)

### Explorateur de la base

![Explorateur DuckDB](docs/captures/explorateur.png)

### Thèmes

| Clair | Dossier d'enquête |
|---|---|
| ![Thème clair](docs/captures/theme-clair.png) | ![Thème dossier d'enquête](docs/captures/theme-dossier.png) |
| **Salle de commandement** | **Bleu institutionnel** |
| ![Thème salle de commandement](docs/captures/theme-commandement.png) | ![Thème bleu institutionnel](docs/captures/theme-institutionnel.png) |

## Démarrage rapide

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# Télécharge les données (SHA-1 vérifié) et construit la base DuckDB
.venv/bin/python DATAS/telecharger.py --construire

./run.sh            # développement : http://127.0.0.1:8000
```

Python 3.12 ou plus récent est nécessaire (Django 6, pandas 3).

## Pages

| URL | Contenu |
|---|---|
| `/` | Vue nationale / régionale : indicateurs clés et évolution, top 5 des types, familles, statistiques par année (avec évolution N-1), carte et classement des départements (taux ou nombre, outre-mer en tableau), matrice famille × type, 100 premières lignes, export CSV |
| `/communes/` | Recherche d'une commune (sans tenir compte des accents, ou par code INSEE) et classement des 50 communes au plus fort taux ou nombre |
| `/communes/<code INSEE>/` | Fiche commune : taux comparé au département, à la France et aux communes de taille comparable ; évolution ; détail avec le statut de diffusion |
| `/sources/` | Sources et téléchargements : description du jeu de données, fichiers officiels (format, taille, date, empreinte SHA-1, usage sur le site) téléchargés directement depuis data.gouv.fr, documentation et atlas, export de la sélection, comment citer |
| `/export.csv` | Toutes les lignes de la sélection (1 000 000 au plus), produites en flux |
| `/explorateur/` | Explorateur de toutes les tables et vues de la base (filtres croisés, tris, pagination) |

Les filtres sont dans l'adresse de la page : **une vue se partage par simple lien**. Le pied de page
indique si les données sont à jour par rapport à data.gouv.fr.

### Thèmes

Un menu dans l'en-tête propose cinq thèmes : **Scène de crime** (par défaut), **Clair**, **Dossier d'enquête** (papier kraft,
chemises cartonnées, titres façon machine à écrire), **Salle de commandement** (sombre, écran de
supervision) et **Bleu institutionnel** (rapport statistique public). Scène de crime : en-tête noir
et ruban de signalisation jaune et noir. Ce sont de simples ambiances : aucun logo ni élément de charte officielle.

Le choix est appliqué immédiatement et mémorisé dans un cookie `theme` (un an) ; il s'applique aussi
aux graphiques, à la carte, aux pages d'erreur et à l'explorateur. Sans JavaScript, le bouton
« Appliquer » passe par `/theme/`. Les thèmes sont dans `static/css/themes.css` : chacun redéfinit
les variables de `app.css` (couleurs, polices système, palettes `--graph-*` lues par les graphiques),
puis ajoute quelques touches propres. Pour en ajouter un : un bloc `:root[data-theme="code"]` dans
`themes.css` (et dans `explorateur.css`), puis une entrée dans `THEMES` (`config/settings.py`).

## Organisation

```
config/          réglages Django, middlewares de sécurité, URL
donnees/         accès DuckDB (base.py), requêtes (requetes.py), filtres, graphiques Vega-Lite, fraîcheur
tableau/         vues du tableau de bord et filtres de formatage
explorateur/     explorateur de tables (moteur SQL validé + API JSON)
templates/       gabarits HTML (aucun script ni style en ligne)
static/          CSS, JS, bibliothèques Vega hébergées localement (static/vendor/vega, avec licences)
DATAS/           sources, telecharger.py, create_duckdb.py, DUCKDB/delinquance.duckdb
tests/           tests (dont la comparaison aux chiffres officiels)
```

## Données

- `DATAS/telecharger.py` lit le jeu de données sur l'API data.gouv.fr, télécharge le parquet communal
  et le CSV départemental, **vérifie leur SHA-1** et n'accepte que des URL `https://static.data.gouv.fr`.
  Un fichier déjà présent et identique n'est pas retéléchargé.
- `DATAS/create_duckdb.py` vérifie le schéma du parquet, construit la base dans un fichier temporaire
  puis le **substitue d'un coup** : l'application, qui détecte le changement, ne lit jamais une base
  à moitié construite et n'a pas besoin d'être redémarrée.
- La base contient les tables `delinquance`, `communes`, `communes_index`, `familles`, `metadonnees`
  (source, SHA-1, date de construction) et la vue `delinquance_communes`.
- Les référentiels INSEE (`v_commune_2025.csv`, `v_departement_2026.csv`, `v_region_2026.csv`) et le
  contour des départements (`departements_france.geojson`) sont fournis dans `DATAS/`.
  `DATAS/georef-svg.json` n'est pas utilisé.

### Méthode de calcul

- Les arrondissements de Paris, Lyon et Marseille sont exclus des totaux, car ces villes figurent aussi
  en commune entière (dans l'export, la colonne `est_arrondissement` permet de les écarter).
- Les communes sous secret statistique (`est_diffuse = 'ndiff'`) sont complétées par
  `complement_info_nombre` (moyenne publiée par le SSMSI).
- Le taux est recalculé : nombre / population (ou logements pour les cambriolages) × 1000.

La page Sources n'envoie aucun fichier depuis ce serveur : elle lit les métadonnées du jeu de données sur
l'API data.gouv.fr (client `donnees/datagouv.py`, URL fixe, sans redirection, réponse en cache une heure et
copie de secours d'une semaine si l'API est injoignable) et ne crée de lien que vers des adresses HTTPS
data.gouv.fr. La mise à jour des données du site reste une opération serveur (`DATAS/telecharger.py`).

`tests/test_officiel.py` vérifie que les totaux par département, année et type sont **identiques** à la
base départementale officielle (écart < 0,01), sauf pour les « mis en cause » (+0,3 % au total : une
personne peut être comptée dans plusieurs communes).

## Sécurité

- **Exposition réseau** : écoute sur `127.0.0.1` par défaut ; `ALLOWED_HOSTS` est vérifié, ce qui protège
  aussi contre le DNS rebinding. Le mode développement (DEBUG) refuse toute autre adresse.
- **En-têtes** : Content-Security-Policy stricte (`default-src 'none'`, scripts et styles du site
  uniquement, aucun contenu en ligne, aucun CDN), `X-Frame-Options: DENY`, `nosniff`,
  `Referrer-Policy`, `Cross-Origin-Opener-Policy`, `Permissions-Policy`. Les graphiques Vega
  utilisent l'interpréteur d'expressions (pas d'`eval`).
- **DuckDB** : lecture seule, `enable_external_access = false` (aucun accès fichier ou réseau depuis le
  SQL), pas de chargement d'extension, configuration verrouillée, mémoire et threads limités, délai
  maximal par requête. Toutes les valeurs passent en paramètres ; les identifiants de l'explorateur sont
  validés contre le catalogue.
- **Entrées** : filtres validés contre les valeurs de la base, corps de requête limité à 64 Ko, nombre
  de filtres, de valeurs, de tris et `offset` bornés, JSON obligatoire et **jeton CSRF** pour l'API de
  l'explorateur, messages d'erreur génériques (le détail va dans le journal).
- **Erreurs** : pages 400, 403, 404, 429, 500 et 503 aux couleurs du site (réponses JSON pour l'API),
  sans détail technique ; un échec CSRF est consigné dans le journal. La page 400 ne reprend jamais
  l'hôte ni l'adresse demandés.
- **Thème** : valeur du cookie prise dans une liste fermée, retour de `/theme/` limité aux chemins
  locaux (pas de redirection ouverte), `Vary: Cookie` sur les pages HTML.
- **Débit** : limite par adresse IP (export : 5/min, API : 120/min, explorateur : 240/min) et 2 exports
  simultanés au plus. L'export CSV est produit en flux et neutralise les formules (injection CSV).
- **Secrets** : `DJANGO_SECRET_KEY` ou fichier `.secret_key` créé avec les droits 600 (exclu de git).
- **Dépendances** : versions figées dans `requirements.txt`, contrôle avec
  `.venv/bin/pip-audit -r requirements.txt` ; bibliothèques JavaScript hébergées localement avec leurs
  empreintes (`static/vendor/vega/SHA256SUMS`).

## Production

```bash
DJANGO_ALLOWED_HOSTS=delinquance.exemple.fr DJANGO_HTTPS=1 DJANGO_DERRIERE_PROXY=1 ./run.sh prod
```

`./run.sh prod` lance `manage.py check --deploy`, `collectstatic` puis Gunicorn sur `127.0.0.1:8000`.
Placer devant un proxy HTTPS (nginx, Caddy) qui transmet `X-Forwarded-Proto`. Derrière un proxy, la
limite de débit voit l'adresse du proxy : en configurer aussi une au niveau du proxy.

| Variable | Rôle |
|---|---|
| `DJANGO_DEBUG=1` | mode développement (jamais en production) |
| `DJANGO_SECRET_KEY` | clé secrète (sinon `.secret_key`) |
| `DJANGO_ALLOWED_HOSTS` | noms d'hôte acceptés, séparés par des virgules |
| `DJANGO_HTTPS=1` | redirection HTTPS, cookies sécurisés, HSTS |
| `DJANGO_DERRIERE_PROXY=1` | faire confiance à `X-Forwarded-Proto` |
| `DELINQUANCE_DUCKDB` | chemin de la base |
| `DELINQUANCE_VERIFIER_DATAGOUV=0` | pas d'appel à data.gouv.fr (hors ligne) |
| `DELINQUANCE_EXPLORATEUR=0` | désactive l'explorateur |
| `DELINQUANCE_THEME` | thème par défaut : `scene` (sinon `clair`, `dossier`, `commandement`, `institutionnel`) |

## Développement

```bash
.venv/bin/python manage.py test tests     # 72 tests
.venv/bin/ruff check .                    # qualité du code
.venv/bin/pip-audit -r requirements.txt   # vulnérabilités connues
```

## Licence

Code : MIT. Données : Licence Ouverte / Open Licence (SSMSI, ministère de l'Intérieur).
Bibliothèques Vega : BSD-3-Clause (voir `static/vendor/vega/`).
