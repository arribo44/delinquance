"""
Client de l'API data.gouv.fr pour le jeu de données du SSMSI.

Partagé par la page « Sources et téléchargements » et la vérification de fraîcheur.

- Un seul appel sortant, vers une URL fixe (pas d'URL fournie par l'utilisateur) ;
  la réponse est mise en cache une heure, et une copie de secours est gardée une
  semaine pour rester utile si data.gouv.fr est injoignable.
- Les liens de téléchargement ne sont affichés que s'ils pointent en HTTPS vers
  un hôte data.gouv.fr : le site ne relaie jamais une adresse arbitraire.
- Le site ne télécharge rien pour le visiteur : les fichiers sont servis par
  data.gouv.fr (aucune charge ni stockage sur ce serveur).
"""

import logging
from dataclasses import dataclass
from urllib.parse import urlparse

import requests
from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

logger = logging.getLogger(__name__)

HOTES_AUTORISES = {"static.data.gouv.fr", "www.data.gouv.fr", "data.gouv.fr"}
CLE_CACHE = "datagouv:jeu"
CLE_SECOURS = "datagouv:jeu:secours"
DUREE_CACHE = 3600
DUREE_SECOURS = 7 * 24 * 3600
FORMATS_DONNEES = {"csv", "csv.gz", "parquet", "xlsx", "xls", "json", "zip"}
LICENCES = {
    "lov2": ("Licence Ouverte / Open Licence 2.0", "https://www.etalab.gouv.fr/licence-ouverte-open-licence/"),
    "fr-lo": ("Licence Ouverte / Open Licence", "https://www.etalab.gouv.fr/licence-ouverte-open-licence/"),
}
FREQUENCES = {"annual": "annuelle", "semiannual": "semestrielle", "quarterly": "trimestrielle",
              "monthly": "mensuelle", "weekly": "hebdomadaire", "daily": "quotidienne",
              "irregular": "irrégulière", "unknown": "inconnue"}


class DataGouvIndisponible(Exception):
    pass


def url_sure(url):
    """L'URL si elle est en HTTPS sur un hôte data.gouv.fr, sinon None"""
    if not isinstance(url, str):
        return None
    u = urlparse(url)
    return url if u.scheme == "https" and u.hostname in HOTES_AUTORISES else None


def url_jeu():
    return f"https://www.data.gouv.fr/datasets/{settings.DATAGOUV_DATASET_ID}/"


@dataclass
class Ressource:
    id: str
    titre: str
    format: str
    type: str
    taille: int | None
    maj: str
    url: str | None
    sha1: str | None

    @property
    def est_donnee(self):
        return self.format in FORMATS_DONNEES

    @property
    def code(self):
        """Préfixe du titre (COM, COM COMPL, DEP, REG) pour les bases statistiques"""
        return self.titre.split(" - ", 1)[0].strip() if " - " in self.titre else ""

    @property
    def niveau(self):
        return {"COM": "communale", "COM COMPL": "communale (complément)",
                "DEP": "départementale", "REG": "régionale"}.get(self.code, "")


def _ressource(brute):
    checksum = brute.get("checksum") or {}
    taille = brute.get("filesize")
    return Ressource(
        id=str(brute.get("id", "")),
        titre=str(brute.get("title") or "").strip(),
        format=str(brute.get("format") or "").lower(),
        type=str(brute.get("type") or ""),
        taille=taille if isinstance(taille, int) and taille >= 0 else None,
        maj=str(brute.get("last_modified") or "")[:10],
        url=url_sure(brute.get("url")),
        sha1=checksum.get("value") if checksum.get("type") == "sha1" else None,
    )


def _normaliser(jeu):
    licence = LICENCES.get(jeu.get("license"), (jeu.get("license") or "non précisée", None))
    couverture = jeu.get("temporal_coverage") or {}
    return {
        "titre": str(jeu.get("title") or "").strip(),
        "producteur": str((jeu.get("organization") or {}).get("name") or ""),
        "licence": licence[0],
        "licence_url": licence[1],
        "frequence": FREQUENCES.get(jeu.get("frequency"), jeu.get("frequency") or ""),
        "debut": str(couverture.get("start") or "")[:4],
        "fin": str(couverture.get("end") or "")[:4],
        "maj": str(jeu.get("last_modified") or "")[:10],
        "page": url_sure(jeu.get("page")) or url_jeu(),
        "ressources": [_ressource(r) for r in jeu.get("resources", []) if isinstance(r, dict)],
    }


def jeu_de_donnees():
    """Métadonnées normalisées du jeu de données, avec la date de vérification.

    Renvoie (jeu, perime) : `perime` vaut True si data.gouv.fr est injoignable et
    que la copie de secours est utilisée. Lève DataGouvIndisponible sans copie.
    """
    resultat = cache.get(CLE_CACHE)
    if resultat is not None:
        return resultat, resultat.get("perime", False)
    if not settings.DATAGOUV_VERIFIER:
        raise DataGouvIndisponible("vérification désactivée")
    try:
        reponse = requests.get(
            f"{settings.DATAGOUV_API}/datasets/{settings.DATAGOUV_DATASET_ID}/",
            timeout=5, allow_redirects=False,
            headers={"Accept": "application/json", "User-Agent": "dashboard-delinquance"},
        )
        reponse.raise_for_status()
        resultat = _normaliser(reponse.json())
    except (requests.RequestException, ValueError, AttributeError, TypeError) as e:
        logger.warning("API data.gouv.fr injoignable : %s", e)
        secours = cache.get(CLE_SECOURS)
        if secours is None:
            raise DataGouvIndisponible(str(e)) from e
        secours = {**secours, "perime": True}
        cache.set(CLE_CACHE, secours, 600)  # nouvel essai dans 10 minutes
        return secours, True
    resultat["verifie_le"] = timezone.localtime().strftime("%d/%m/%Y à %H:%M")
    cache.set(CLE_CACHE, resultat, DUREE_CACHE)
    cache.set(CLE_SECOURS, resultat, DUREE_SECOURS)
    return resultat, False


def ressource_parquet_communale(jeu):
    for r in jeu["ressources"]:
        if r.format == "parquet" and r.code == "COM":
            return r
    return None
