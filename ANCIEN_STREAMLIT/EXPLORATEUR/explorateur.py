#!/usr/bin/env python3
"""
Explorateur web des tables de la base DuckDB.

Petit serveur HTTP (bibliothèque standard + duckdb) qui sert une page HTML
et une API JSON. Les filtres croisés, tris et la pagination sont exécutés
en SQL par DuckDB : le navigateur ne reçoit qu'une page de lignes à la fois.

Usage :
    python EXPLORATEUR/explorateur.py [--port 8502] [--host 127.0.0.1]
"""

import argparse
import json
import math
import threading
import time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, parse_qs

import duckdb

BASE_DIR = Path(__file__).resolve().parent
DUCKDB_FILE = BASE_DIR.parent / "DATAS" / "DUCKDB" / "delinquance.duckdb"
INDEX_FILE = BASE_DIR / "index.html"

DEFAULT_TABLE = "delinquance_communes"
SELECT_MAX_DISTINCT = 200   # en dessous : filtre par liste déroulante
FACET_LIMIT = 500           # nombre maximal de valeurs proposées dans une liste
MAX_PAGE_SIZE = 1000
NUMERIC_TYPES = ("TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT", "UTINYINT", "USMALLINT",
                 "UINTEGER", "UBIGINT", "FLOAT", "REAL", "DOUBLE", "DECIMAL")


class BadRequest(Exception):
    pass


def quote(identifier):
    """Identifiant SQL entre guillemets (appelé uniquement sur des noms validés)"""
    return '"' + identifier.replace('"', '""') + '"'


def clean(value):
    """Valeur sérialisable en JSON strict (NaN/inf -> null)"""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


class Explorer:
    def __init__(self, db_path):
        self.conn = duckdb.connect(str(db_path), read_only=True)
        self._schemas = {}
        self._lock = threading.Lock()

    def query(self, sql, params=None):
        # Un curseur par requête : le serveur traite chaque requête dans son propre thread
        with self.conn.cursor() as cur:
            return cur.execute(sql, params or []).fetchall()

    def tables(self):
        rows = self.query("""
            SELECT table_name, table_type FROM information_schema.tables
            WHERE table_schema = 'main' ORDER BY table_name
        """)
        return [{"name": name, "type": "vue" if kind == "VIEW" else "table"} for name, kind in rows]

    def schema(self, table):
        """Colonnes de la table avec le type de filtre adapté (mis en cache)"""
        with self._lock:
            if table in self._schemas:
                return self._schemas[table]
        if table not in {t["name"] for t in self.tables()}:
            raise BadRequest(f"Table inconnue : {table}")

        described = self.query(f"DESCRIBE {quote(table)}")
        names = [row[0] for row in described]
        distinct_counts = self.query(
            "SELECT " + ", ".join(f"count(DISTINCT {quote(n)})" for n in names) + f" FROM {quote(table)}"
        )[0]

        columns = []
        for (name, col_type, *_), n_distinct in zip(described, distinct_counts):
            numeric = col_type.startswith(NUMERIC_TYPES)
            if n_distinct <= SELECT_MAX_DISTINCT:
                kind = "select"
            elif numeric:
                kind = "range"
            else:
                kind = "text"
            columns.append({"name": name, "type": col_type, "numeric": numeric,
                            "kind": kind, "distinct": n_distinct})

        schema = {"table": table, "columns": columns}
        with self._lock:
            self._schemas[table] = schema
        return schema

    def where(self, schema, filters, exclude=None):
        """Clause WHERE paramétrée ; `exclude` ignore le filtre d'une colonne (pour ses facettes)"""
        by_name = {c["name"]: c for c in schema["columns"]}
        clauses, params = [], []
        for name, flt in (filters or {}).items():
            if name == exclude:
                continue
            if name not in by_name:
                raise BadRequest(f"Colonne inconnue : {name}")
            col = quote(name)
            kind = by_name[name]["kind"]

            if kind == "select" and flt.get("values"):
                values = flt["values"]
                parts = []
                non_null = [v for v in values if v is not None]
                if non_null:
                    parts.append(f"{col} IN ({', '.join('?' for _ in non_null)})")
                    params.extend(non_null)
                if len(non_null) < len(values):
                    parts.append(f"{col} IS NULL")
                clauses.append("(" + " OR ".join(parts) + ")")
            elif kind == "range":
                if flt.get("min") is not None:
                    clauses.append(f"{col} >= ?")
                    params.append(float(flt["min"]))
                if flt.get("max") is not None:
                    clauses.append(f"{col} <= ?")
                    params.append(float(flt["max"]))
            elif kind == "text" and flt.get("contains"):
                clauses.append(f"contains(lower(CAST({col} AS VARCHAR)), lower(?))")
                params.append(str(flt["contains"]))

        return ("WHERE " + " AND ".join(clauses)) if clauses else "", params

    def rows(self, request):
        schema = self.schema(request.get("table", DEFAULT_TABLE))
        names = [c["name"] for c in schema["columns"]]
        where, params = self.where(schema, request.get("filters"))
        limit = max(1, min(int(request.get("limit", 100)), MAX_PAGE_SIZE))
        offset = max(0, int(request.get("offset", 0)))

        order = []
        for s in request.get("sort") or []:
            if s.get("col") not in names:
                raise BadRequest(f"Colonne de tri inconnue : {s.get('col')}")
            direction = "DESC" if s.get("dir") == "desc" else "ASC"
            order.append(f"{quote(s['col'])} {direction} NULLS LAST")
        # Départage par toutes les colonnes pour une pagination stable
        order += [quote(n) for n in names if all(n != s["col"] for s in request.get("sort") or [])]

        start = time.perf_counter()
        table = quote(schema["table"])
        total = self.query(f"SELECT count(*) FROM {table} {where}", params)[0][0]
        rows = self.query(
            f"SELECT * FROM {table} {where} ORDER BY {', '.join(order)} LIMIT {limit} OFFSET {offset}",
            params,
        )
        return {
            "total": total,
            "offset": offset,
            "rows": [[clean(v) for v in row] for row in rows],
            "ms": round((time.perf_counter() - start) * 1000),
        }

    def facets(self, request):
        """Valeurs (et effectifs) de chaque colonne à liste, compte tenu des autres filtres"""
        schema = self.schema(request.get("table", DEFAULT_TABLE))
        filters = request.get("filters") or {}
        table = quote(schema["table"])
        result = {}
        for column in schema["columns"]:
            if column["kind"] != "select":
                continue
            where, params = self.where(schema, filters, exclude=column["name"])
            col = quote(column["name"])
            values = self.query(
                f"SELECT {col}, count(*) FROM {table} {where} GROUP BY 1 ORDER BY 1 NULLS LAST LIMIT {FACET_LIMIT}",
                params,
            )
            result[column["name"]] = [[clean(v), n] for v, n in values]
        return result


class Handler(BaseHTTPRequestHandler):
    explorer: Explorer = None

    def send_json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def handle_api(self, action):
        try:
            action()
        except (BadRequest, ValueError, TypeError, KeyError) as e:
            self.send_json({"error": str(e)}, 400)
        except duckdb.Error as e:
            self.send_json({"error": f"Erreur DuckDB : {e}"}, 500)

    def do_GET(self):
        url = urlparse(self.path)
        if url.path in ("/", "/index.html"):
            body = INDEX_FILE.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif url.path == "/api/tables":
            self.handle_api(lambda: self.send_json(
                {"tables": self.explorer.tables(), "default": DEFAULT_TABLE}))
        elif url.path == "/api/schema":
            table = parse_qs(url.query).get("table", [DEFAULT_TABLE])[0]
            self.handle_api(lambda: self.send_json(self.explorer.schema(table)))
        else:
            self.send_json({"error": "Introuvable"}, 404)

    def do_POST(self):
        url = urlparse(self.path)
        routes = {"/api/rows": self.explorer.rows, "/api/facets": self.explorer.facets}
        if url.path not in routes:
            self.send_json({"error": "Introuvable"}, 404)
            return

        def action():
            length = int(self.headers.get("Content-Length", 0))
            request = json.loads(self.rfile.read(length) or b"{}")
            self.send_json(routes[url.path](request))

        self.handle_api(action)

    def log_message(self, format, *args):
        pass  # pas de journal par requête


def main():
    parser = argparse.ArgumentParser(description="Explorateur web de la base DuckDB")
    parser.add_argument("--host", default="127.0.0.1",
                        help="adresse d'écoute (0.0.0.0 pour un accès depuis le réseau)")
    parser.add_argument("--port", type=int, default=8502)
    parser.add_argument("--db", type=Path, default=DUCKDB_FILE, help="chemin de la base DuckDB")
    args = parser.parse_args()

    if not args.db.exists():
        raise SystemExit(f"Base DuckDB introuvable : {args.db}. Lancer `python DATAS/create_duckdb.py`.")

    Handler.explorer = Explorer(args.db)
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Explorateur DuckDB : http://{args.host}:{args.port}  (Ctrl+C pour arrêter)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
