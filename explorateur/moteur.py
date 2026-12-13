"""
Moteur de l'explorateur : filtres croisés, tris et pagination exécutés en SQL.

Les noms de table et de colonne reçus sont validés contre le catalogue DuckDB
avant d'être cités dans le SQL ; toutes les valeurs passent en paramètres.
Chaque requête est bornée (nombre de filtres, de valeurs, de tris, offset, délai).
"""

import math
import threading
import time

from donnees.base import requete_lignes, version

TABLE_DEFAUT = "delinquance_communes"
SELECT_MAX_DISTINCT = 200   # en dessous : filtre par liste déroulante
FACETTES_MAX = 500          # valeurs proposées au plus dans une liste
TAILLE_PAGE_MAX = 1000
OFFSET_MAX = 10_000_000
FILTRES_MAX = 50
VALEURS_MAX = SELECT_MAX_DISTINCT
TRIS_MAX = 5
TEXTE_MAX = 200
TIMEOUT_SCHEMA = 60
TYPES_NUMERIQUES = ("TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT", "UTINYINT", "USMALLINT",
                    "UINTEGER", "UBIGINT", "FLOAT", "REAL", "DOUBLE", "DECIMAL")


class RequeteInvalide(Exception):
    """Requête refusée : le message est destiné à l'utilisateur"""


def citer(identifiant):
    """Identifiant SQL entre guillemets (appelé uniquement sur des noms validés)"""
    return '"' + identifiant.replace('"', '""') + '"'


def propre(valeur):
    """Valeur sérialisable en JSON strict (NaN/inf -> null)"""
    if isinstance(valeur, float) and not math.isfinite(valeur):
        return None
    if valeur is None or isinstance(valeur, (bool, int, float, str)):
        return valeur
    return str(valeur)


def entier(valeur, defaut, minimum, maximum, nom):
    try:
        n = int(valeur if valeur is not None else defaut)
    except (TypeError, ValueError):
        raise RequeteInvalide(f"Paramètre {nom} invalide") from None
    return max(minimum, min(n, maximum))


def nombre(valeur, nom):
    if valeur is None:
        return None
    if isinstance(valeur, bool) or not isinstance(valeur, (int, float, str)):
        raise RequeteInvalide(f"Borne invalide pour {nom}")
    try:
        n = float(valeur)
    except ValueError:
        raise RequeteInvalide(f"Borne invalide pour {nom}") from None
    if not math.isfinite(n):
        raise RequeteInvalide(f"Borne invalide pour {nom}")
    return n


class Explorateur:
    def __init__(self):
        self._schemas = {}
        self._verrou = threading.Lock()

    def tables(self):
        lignes = requete_lignes("""
            SELECT table_name, table_type FROM information_schema.tables
            WHERE table_schema = 'main' ORDER BY table_name
        """)
        return [{"name": nom, "type": "vue" if genre == "VIEW" else "table"} for nom, genre in lignes]

    def schema(self, table):
        """Colonnes de la table avec le type de filtre adapté (en cache par version de la base)"""
        if not isinstance(table, str):
            raise RequeteInvalide("Table invalide")
        cle = (version(), table)
        with self._verrou:
            if cle in self._schemas:
                return self._schemas[cle]
        if table not in {t["name"] for t in self.tables()}:
            raise RequeteInvalide("Table inconnue")

        decrit = requete_lignes(f"DESCRIBE {citer(table)}")
        noms = [ligne[0] for ligne in decrit]
        distincts = requete_lignes(
            "SELECT " + ", ".join(f"count(DISTINCT {citer(n)})" for n in noms) + f" FROM {citer(table)}",
            timeout=TIMEOUT_SCHEMA,
        )[0]

        colonnes = []
        for (nom, type_col, *_), n_distinct in zip(decrit, distincts, strict=True):
            numerique = type_col.startswith(TYPES_NUMERIQUES)
            if n_distinct <= SELECT_MAX_DISTINCT:
                genre = "select"
            elif numerique:
                genre = "range"
            else:
                genre = "text"
            colonnes.append({"name": nom, "type": type_col, "numeric": numerique,
                             "kind": genre, "distinct": n_distinct})

        schema = {"table": table, "columns": colonnes}
        with self._verrou:
            self._schemas = {k: v for k, v in self._schemas.items() if k[0] == cle[0]}
            self._schemas[cle] = schema
        return schema

    def where(self, schema, filtres, exclure=None):
        """Clause WHERE paramétrée ; `exclure` ignore le filtre d'une colonne (pour ses facettes)"""
        if filtres is None:
            filtres = {}
        if not isinstance(filtres, dict):
            raise RequeteInvalide("Filtres invalides")
        if len(filtres) > FILTRES_MAX:
            raise RequeteInvalide("Trop de filtres")
        par_nom = {c["name"]: c for c in schema["columns"]}
        clauses, params = [], []
        for nom, flt in filtres.items():
            if nom == exclure:
                continue
            if nom not in par_nom:
                raise RequeteInvalide("Colonne inconnue")
            if not isinstance(flt, dict):
                raise RequeteInvalide("Filtre invalide")
            col = citer(nom)
            genre = par_nom[nom]["kind"]

            if genre == "select" and flt.get("values"):
                valeurs = flt["values"]
                if not isinstance(valeurs, list) or len(valeurs) > VALEURS_MAX:
                    raise RequeteInvalide("Liste de valeurs invalide")
                if any(not (v is None or isinstance(v, (str, int, float, bool))) for v in valeurs):
                    raise RequeteInvalide("Valeur de filtre invalide")
                non_nulles = [v for v in valeurs if v is not None]
                parties = []
                if non_nulles:
                    parties.append(f"{col} IN ({', '.join('?' for _ in non_nulles)})")
                    params.extend(non_nulles)
                if len(non_nulles) < len(valeurs):
                    parties.append(f"{col} IS NULL")
                clauses.append("(" + " OR ".join(parties) + ")")
            elif genre == "range":
                for borne, operateur in (("min", ">="), ("max", "<=")):
                    n = nombre(flt.get(borne), nom)
                    if n is not None:
                        clauses.append(f"{col} {operateur} ?")
                        params.append(n)
            elif genre == "text" and flt.get("contains"):
                texte = flt["contains"]
                if not isinstance(texte, str) or len(texte) > TEXTE_MAX:
                    raise RequeteInvalide("Texte de filtre invalide")
                clauses.append(f"contains(lower(CAST({col} AS VARCHAR)), lower(?))")
                params.append(texte)

        return ("WHERE " + " AND ".join(clauses)) if clauses else "", params

    def lignes(self, demande):
        schema = self.schema(demande.get("table", TABLE_DEFAUT))
        noms = [c["name"] for c in schema["columns"]]
        where, params = self.where(schema, demande.get("filters"))
        limite = entier(demande.get("limit"), 100, 1, TAILLE_PAGE_MAX, "limit")
        offset = entier(demande.get("offset"), 0, 0, OFFSET_MAX, "offset")

        tris = demande.get("sort") or []
        if not isinstance(tris, list) or len(tris) > TRIS_MAX:
            raise RequeteInvalide("Tri invalide")
        ordre, tries = [], set()
        for s in tris:
            if not isinstance(s, dict) or s.get("col") not in noms or s["col"] in tries:
                raise RequeteInvalide("Colonne de tri inconnue")
            tries.add(s["col"])
            sens = "DESC" if s.get("dir") == "desc" else "ASC"
            ordre.append(f"{citer(s['col'])} {sens} NULLS LAST")
        # Départage par toutes les colonnes pour une pagination stable
        ordre += [citer(n) for n in noms if n not in tries]

        debut = time.perf_counter()
        table = citer(schema["table"])
        total = requete_lignes(f"SELECT count(*) FROM {table} {where}", params)[0][0]
        # Au-delà de la dernière page : rien à trier ni à lire
        offset = min(offset, max(0, total - 1) // limite * limite)
        lignes = []
        if total:
            lignes = requete_lignes(
                f"SELECT * FROM {table} {where} ORDER BY {', '.join(ordre)} LIMIT {limite} OFFSET {offset}",
                params,
            )
        return {
            "total": total,
            "offset": offset,
            "rows": [[propre(v) for v in ligne] for ligne in lignes],
            "ms": round((time.perf_counter() - debut) * 1000),
        }

    def facettes(self, demande):
        """Valeurs (et effectifs) de chaque colonne à liste, compte tenu des autres filtres"""
        schema = self.schema(demande.get("table", TABLE_DEFAUT))
        filtres = demande.get("filters") or {}
        self.where(schema, filtres)  # validation complète avant toute requête
        table = citer(schema["table"])
        resultat = {}
        for colonne in schema["columns"]:
            if colonne["kind"] != "select":
                continue
            where, params = self.where(schema, filtres, exclure=colonne["name"])
            col = citer(colonne["name"])
            valeurs = requete_lignes(
                f"SELECT {col}, count(*) FROM {table} {where} GROUP BY 1 ORDER BY 1 NULLS LAST LIMIT {FACETTES_MAX}",
                params,
            )
            resultat[colonne["name"]] = [[propre(v), n] for v, n in valeurs]
        return resultat


explorateur = Explorateur()
