#!/usr/bin/env python3
"""
Crée la base DuckDB à partir du fichier parquet du SSMSI, enrichie des colonnes
région, département et famille de délinquance.

- Le parquet utilisé est le plus récent `delinquance_*.parquet` du dossier DATAS
  (ou celui passé en argument).
- La base est construite dans un fichier temporaire puis substituée d'un coup
  (os.replace) : le dashboard ne lit jamais une base à moitié construite.
- Le schéma du parquet est vérifié avant construction.
- La table `metadonnees` garde la trace de la source (nom, SHA-1, ressource data.gouv).

Usage :
    python DATAS/create_duckdb.py [chemin/vers/fichier.parquet]
"""

import argparse
import hashlib
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

import duckdb

DATA_DIR = Path(__file__).resolve().parent
DEPARTEMENTS_FILE = DATA_DIR / "v_departement_2026.csv"
REGIONS_FILE = DATA_DIR / "v_region_2026.csv"
COMMUNES_FILE = DATA_DIR / "v_commune_2025.csv"
DUCKDB_DIR = DATA_DIR / "DUCKDB"
DUCKDB_FILE = DUCKDB_DIR / "delinquance.duckdb"

COLONNES_ATTENDUES = {
    "CODGEO_2026", "annee", "indicateur", "unite_de_compte", "nombre", "taux_pour_mille",
    "est_diffuse", "insee_pop", "insee_pop_millesime", "insee_log", "insee_log_millesime",
    "complement_info_nombre", "complement_info_taux",
}

# Familles de délinquance (indicateur -> famille)
FAMILLES = {
    "Violences": ["Violences physiques intrafamiliales", "Violences physiques hors cadre familial",
                  "Violences sexuelles"],
    "Vols": ["Vols avec armes", "Vols violents sans arme", "Vols de véhicule",
             "Vols dans les véhicules", "Cambriolages de logement",
             "Vols sans violence contre des personnes",
             "Vols d'accessoires sur véhicules"],
    "Stupéfiants": ["Usage de stupéfiants", "Usage de stupéfiants (AFD)",
                    "Trafic de stupéfiants"],
    "Destructions": ["Destructions et dégradations volontaires"],
    "Fraudes": ["Escroqueries et fraudes aux moyens de paiement"],
}


def sha1(chemin):
    h = hashlib.sha1(usedforsecurity=False)  # empreinte de traçabilité, comparée à data.gouv.fr
    with open(chemin, "rb") as f:
        for bloc in iter(lambda: f.read(1 << 20), b""):
            h.update(bloc)
    return h.hexdigest()


def parquet_par_defaut():
    candidats = sorted(DATA_DIR.glob("delinquance_*.parquet"))
    if not candidats:
        sys.exit("Aucun fichier delinquance_*.parquet dans DATAS/ : lancer d'abord DATAS/telecharger.py")
    return candidats[-1]  # nom daté AAAAMMJJ : le dernier est le plus récent


def construire(parquet, cible):
    conn = duckdb.connect(str(cible))
    lire = lambda chemin: f"read_csv('{chemin}', all_varchar = true)"  # noqa: E731
    # Les chemins sont des constantes du script ou un argument de l'opérateur : on refuse
    # tout de même une apostrophe qui casserait le littéral SQL.
    for chemin in (parquet, DEPARTEMENTS_FILE, REGIONS_FILE, COMMUNES_FILE):
        if "'" in str(chemin):
            sys.exit(f"Chemin refusé (apostrophe) : {chemin}")

    colonnes = {r[0] for r in conn.execute(f"DESCRIBE SELECT * FROM read_parquet('{parquet}')").fetchall()}
    manquantes = COLONNES_ATTENDUES - colonnes
    if manquantes:
        sys.exit(f"Colonnes absentes du parquet : {sorted(manquantes)}")

    print("Création de la table des familles...")
    conn.execute("CREATE TABLE familles (indicateur VARCHAR PRIMARY KEY, famille VARCHAR)")
    conn.executemany("INSERT INTO familles VALUES (?, ?)",
                     [(i, f) for f, inds in FAMILLES.items() for i in inds])

    print("Création de la table des communes...")
    # Communes et arrondissements municipaux (Paris, Lyon, Marseille)
    conn.execute(f"""
        CREATE TABLE communes AS
        SELECT COM AS CODGEO_2026, LIBELLE AS nom_commune, TYPECOM AS type_commune
        FROM {lire(COMMUNES_FILE)}
        WHERE TYPECOM IN ('COM', 'ARM')
    """)

    print("Création de la table delinquance...")
    # Code département : 3 caractères pour l'outre-mer (971..976), 2 sinon (dont 2A/2B)
    conn.execute(f"""
        CREATE TABLE delinquance AS
        WITH deps AS (SELECT DEP, REG, NCCENR AS LIB_DPT FROM {lire(DEPARTEMENTS_FILE)}),
        regs AS (SELECT REG, NCCENR AS LIB_REGION FROM {lire(REGIONS_FILE)}),
        src AS (
            SELECT *,
                CASE WHEN CODGEO_2026 LIKE '97%' THEN left(CODGEO_2026, 3)
                     ELSE left(CODGEO_2026, 2) END AS COD_DPT
            FROM read_parquet('{parquet}')
        )
        SELECT
            src.CODGEO_2026, src.annee, src.indicateur, src.unite_de_compte,
            src.nombre, src.taux_pour_mille, src.est_diffuse,
            src.insee_pop, src.insee_pop_millesime, src.insee_log, src.insee_log_millesime,
            src.complement_info_nombre, src.complement_info_taux,
            src.COD_DPT,
            coalesce(nfc_normalize(deps.LIB_DPT), 'Inconnue') AS LIB_DPT,
            coalesce(deps.REG, '00') AS COD_REGION,
            coalesce(nfc_normalize(regs.LIB_REGION), 'Inconnue') AS LIB_REGION,
            coalesce(familles.famille, src.indicateur) AS famille,
            -- Paris, Lyon et Marseille figurent en commune entière et par arrondissement :
            -- les arrondissements sont exclus des totaux pour ne pas compter deux fois
            coalesce(communes.type_commune = 'ARM', false) AS est_arrondissement
        FROM src
        LEFT JOIN deps ON deps.DEP = src.COD_DPT
        LEFT JOIN regs ON regs.REG = deps.REG
        LEFT JOIN familles ON familles.indicateur = src.indicateur
        LEFT JOIN communes ON communes.CODGEO_2026 = src.CODGEO_2026
        ORDER BY src.annee, src.COD_DPT, src.indicateur
    """)
    # Pas d'index : moteur colonnaire, le tri rend efficaces les filtres année/département.

    print("Création de l'index des communes...")
    conn.execute("""
        CREATE TABLE communes_index AS
        SELECT d.CODGEO_2026, c.nom_commune,
               any_value(d.COD_DPT) AS DEP, any_value(d.LIB_DPT) AS LIB_DPT,
               any_value(d.LIB_REGION) AS LIB_REGION,
               bool_or(d.est_arrondissement) AS est_arrondissement,
               max_by(d.insee_pop, d.annee) AS population
        FROM delinquance d
        LEFT JOIN communes c USING (CODGEO_2026)
        GROUP BY d.CODGEO_2026, c.nom_commune
    """)

    print("Création de la vue delinquance_communes (avec le nom de commune)...")
    conn.execute("""
        CREATE VIEW delinquance_communes AS
        SELECT d.CODGEO_2026, c.nom_commune, d.* EXCLUDE (CODGEO_2026)
        FROM delinquance d
        LEFT JOIN communes c USING (CODGEO_2026)
    """)

    print("Enregistrement des métadonnées...")
    meta = {
        "source_fichier": parquet.name,
        "source_sha1": sha1(parquet),
        "date_construction": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    provenance = parquet.with_name(parquet.name + ".source.json")
    if provenance.exists():
        infos = json.loads(provenance.read_text(encoding="utf-8"))
        meta.update({f"datagouv_{k}": str(v) for k, v in infos.items()
                     if k in ("resource_id", "url", "last_modified", "titre")})
    conn.execute("CREATE TABLE metadonnees (cle VARCHAR PRIMARY KEY, valeur VARCHAR)")
    conn.executemany("INSERT INTO metadonnees VALUES (?, ?)", list(meta.items()))

    print("\nVérification des données...")
    print(f"  - Total lignes dans delinquance : {conn.execute('SELECT count(*) FROM delinquance').fetchone()[0]}")
    inconnus = conn.execute("""
        SELECT COD_DPT, count(*) FROM delinquance
        WHERE LIB_DPT = 'Inconnue' OR LIB_REGION = 'Inconnue' GROUP BY ALL ORDER BY 1
    """).fetchall()
    print(f"  - Départements/régions inconnus : {inconnus or 'aucun'}")
    sans_nom = conn.execute("SELECT count(*) FROM communes_index WHERE nom_commune IS NULL").fetchone()[0]
    print(f"  - Communes sans nom dans le référentiel INSEE : {sans_nom}")
    conn.execute("CHECKPOINT")
    conn.close()
    return meta


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("parquet", nargs="?", type=Path, help="fichier parquet source")
    args = parser.parse_args()
    parquet = (args.parquet or parquet_par_defaut()).resolve()
    if not parquet.is_file():
        sys.exit(f"Fichier introuvable : {parquet}")

    DUCKDB_DIR.mkdir(parents=True, exist_ok=True)
    temporaire = DUCKDB_FILE.with_name(DUCKDB_FILE.name + ".tmp")
    for f in (temporaire, temporaire.with_name(temporaire.name + ".wal")):
        f.unlink(missing_ok=True)
    print(f"Source : {parquet.name}")
    try:
        meta = construire(parquet, temporaire)
    except BaseException:
        temporaire.unlink(missing_ok=True)
        raise
    os.chmod(temporaire, 0o644)
    os.replace(temporaire, DUCKDB_FILE)  # substitution atomique
    print(f"\n✅ Base DuckDB créée : {DUCKDB_FILE} (SHA-1 source {meta['source_sha1']})")


if __name__ == "__main__":
    main()
