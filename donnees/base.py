"""
Accès à la base DuckDB, partagé par le dashboard et l'explorateur.

- Connexion unique en lecture seule par processus, rouverte quand le fichier
  de la base change (reconstruction par DATAS/create_duckdb.py).
- Durcissement : aucun accès aux fichiers ni au réseau depuis le SQL
  (enable_external_access = false), pas de chargement d'extension, configuration
  verrouillée, mémoire et threads limités.
- Chaque requête a un délai maximal : au-delà, elle est interrompue.
"""

import contextlib
import functools
import logging
import threading

import duckdb
import pandas as pd
from django.conf import settings

logger = logging.getLogger(__name__)


class BaseIntrouvable(Exception):
    """La base DuckDB n'existe pas encore"""


class DelaiDepasse(Exception):
    """Requête interrompue car trop longue"""


_verrou = threading.Lock()
_connexion = None
_version = None


def version():
    """Version de la base : date de modification du fichier, en nanosecondes"""
    try:
        return settings.DUCKDB_FILE.stat().st_mtime_ns
    except FileNotFoundError as e:
        raise BaseIntrouvable(str(settings.DUCKDB_FILE)) from e


def connexion():
    """Connexion partagée, rouverte si la base a été reconstruite"""
    global _connexion, _version
    v = version()
    with _verrou:
        if _connexion is None or _version != v:
            logger.info("Ouverture de la base DuckDB %s", settings.DUCKDB_FILE)
            # L'ancienne connexion n'est pas fermée explicitement : des requêtes d'autres
            # threads peuvent encore l'utiliser ; elle est libérée à la fin de leur exécution.
            _connexion = duckdb.connect(str(settings.DUCKDB_FILE), read_only=True, config={
                "enable_external_access": False,
                "autoinstall_known_extensions": False,
                "autoload_known_extensions": False,
                "allow_community_extensions": False,
                "memory_limit": settings.DUCKDB_MEMORY_LIMIT,
                "threads": settings.DUCKDB_THREADS,
                "lock_configuration": True,
            })
            _version = v
        return _connexion


@contextlib.contextmanager
def _curseur(timeout):
    """Curseur dédié (thread-safe) interrompu au-delà du délai"""
    with connexion().cursor() as cur:
        minuteur = threading.Timer(timeout, cur.interrupt)
        minuteur.start()
        try:
            yield cur
        except duckdb.InterruptException as e:
            raise DelaiDepasse("La requête a dépassé le délai autorisé") from e
        finally:
            minuteur.cancel()


def requete(sql, params=None, timeout=None):
    """Exécute une requête et renvoie un DataFrame"""
    with _curseur(timeout or settings.DUCKDB_TIMEOUT) as cur:
        return cur.execute(sql, params).df()


def requete_lignes(sql, params=None, timeout=None):
    """Exécute une requête et renvoie une liste de tuples"""
    with _curseur(timeout or settings.DUCKDB_TIMEOUT) as cur:
        return cur.execute(sql, params).fetchall()


def flux(sql, params=None, taille_lot=20_000, timeout=None):
    """Générateur : (noms de colonnes, puis lots de lignes), sans tout charger en mémoire"""
    with _curseur(timeout or settings.DUCKDB_TIMEOUT_EXPORT) as cur:
        cur.execute(sql, params)
        yield [d[0] for d in cur.description]
        while lot := cur.fetchmany(taille_lot):
            yield lot


def cache_par_version(maxsize=128):
    """Mémoïse une fonction par version de la base.

    Les arguments doivent être hashables (tuples). Les DataFrames renvoyés sont
    des copies : un appelant ne peut pas modifier le résultat mis en cache.
    """
    def decorateur(fonction):
        en_cache = functools.lru_cache(maxsize=maxsize)(lambda v, *args: fonction(*args))

        @functools.wraps(fonction)
        def enveloppe(*args):
            resultat = en_cache(version(), *args)
            return resultat.copy() if isinstance(resultat, pd.DataFrame) else resultat

        enveloppe.cache_clear = en_cache.cache_clear
        return enveloppe
    return decorateur
