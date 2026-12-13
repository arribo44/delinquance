#!/usr/bin/env python3
"""
Télécharge depuis data.gouv.fr les bases statistiques de la délinquance (SSMSI) :

- COM (parquet)  -> DATAS/delinquance_AAAAMMJJ.parquet   (source du dashboard)
- DEP (csv)      -> DATAS/delinquance_dep_AAAAMMJJ.csv   (référence des tests)

Sécurité :
- seules des URL https://static.data.gouv.fr sont acceptées ;
- le SHA-1 publié par data.gouv.fr est vérifié : un fichier non conforme est rejeté ;
- le fichier est écrit sous un nom temporaire, puis renommé une fois vérifié ;
- un fichier local identique (même SHA-1) n'est pas retéléchargé.

Usage :
    python DATAS/telecharger.py [--construire]
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

import requests

DATA_DIR = Path(__file__).resolve().parent
API = "https://www.data.gouv.fr/api/1"
DATASET_ID = "621df2954fa5a3b5a023e23c"
HOTES_AUTORISES = {"static.data.gouv.fr"}
TAILLE_MAX = 500 * 1024 * 1024
ENTETES = {"User-Agent": "dashboard-delinquance (script de téléchargement)"}


def sha1(chemin):
    # data.gouv.fr ne publie que des SHA-1 : c'est l'empreinte disponible pour vérifier l'intégrité
    h = hashlib.sha1()  # noqa: S324
    with open(chemin, "rb") as f:
        for bloc in iter(lambda: f.read(1 << 20), b""):
            h.update(bloc)
    return h.hexdigest()


def choisir(ressources, fmt, prefixe):
    for r in ressources:
        if r.get("format") == fmt and r.get("title", "").startswith(prefixe):
            return r
    sys.exit(f"Ressource {prefixe} ({fmt}) introuvable dans le jeu de données")


def telecharger(ressource, motif):
    url = ressource["url"]
    u = urlparse(url)
    if u.scheme != "https" or u.hostname not in HOTES_AUTORISES:
        sys.exit(f"URL refusée (hôte non autorisé) : {url}")
    checksum = ressource.get("checksum") or {}
    attendu = checksum.get("value") if checksum.get("type") == "sha1" else None
    if not attendu:
        sys.exit(f"Pas de SHA-1 publié pour {ressource['title']} : téléchargement refusé")

    date = (ressource.get("last_modified") or "")[:10].replace("-", "")
    cible = DATA_DIR / motif.format(date=date)

    # Fichier déjà présent (sous ce nom ou un autre) ?
    for existant in DATA_DIR.glob(motif.format(date="*")):
        if sha1(existant) == attendu:
            print(f"  {existant.name} est déjà à jour (SHA-1 {attendu})")
            return existant, attendu

    print(f"  Téléchargement de {url}")
    temporaire = cible.with_name(cible.name + ".part")
    h = hashlib.sha1()  # noqa: S324
    taille = 0
    with requests.get(url, stream=True, timeout=(10, 120), headers=ENTETES) as r:
        r.raise_for_status()
        with open(temporaire, "wb") as f:
            for bloc in r.iter_content(1 << 20):
                taille += len(bloc)
                if taille > TAILLE_MAX:
                    temporaire.unlink(missing_ok=True)
                    sys.exit("Fichier anormalement volumineux : téléchargement interrompu")
                h.update(bloc)
                f.write(bloc)
    if h.hexdigest() != attendu:
        temporaire.unlink(missing_ok=True)
        sys.exit(f"SHA-1 incorrect pour {cible.name} : {h.hexdigest()} au lieu de {attendu}")
    os.replace(temporaire, cible)
    print(f"  {cible.name} : {taille / 1e6:.1f} Mo, SHA-1 vérifié")
    return cible, attendu


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--construire", action="store_true", help="reconstruire ensuite la base DuckDB")
    args = parser.parse_args()

    reponse = requests.get(f"{API}/datasets/{DATASET_ID}/", timeout=15, headers=ENTETES)
    reponse.raise_for_status()
    dataset = reponse.json()
    print(f"Jeu de données : {dataset['title'].strip()}")

    com = choisir(dataset["resources"], "parquet", "COM")
    parquet, empreinte = telecharger(com, "delinquance_{date}.parquet")
    # Provenance lue par create_duckdb.py (table metadonnees)
    parquet.with_name(parquet.name + ".source.json").write_text(json.dumps({
        "resource_id": com["id"], "url": com["url"], "last_modified": com.get("last_modified"),
        "titre": com["title"], "sha1": empreinte,
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    dep = choisir(dataset["resources"], "csv", "DEP")
    telecharger(dep, "delinquance_dep_{date}.csv")

    if args.construire:
        # Arguments maîtrisés, pas de shell
        subprocess.run([sys.executable, str(DATA_DIR / "create_duckdb.py"), str(parquet)], check=True)  # noqa: S603


if __name__ == "__main__":
    main()
