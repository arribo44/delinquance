#!/bin/bash
# Lancement du tableau de bord délinquance (Django + DuckDB)
#
#   ./run.sh          développement : http://127.0.0.1:8000 (DEBUG, rechargement auto)
#   ./run.sh prod     production : gunicorn sur 127.0.0.1:8000, à placer derrière un proxy HTTPS
#
# Variables : PORT (8000), HOTE (127.0.0.1). Ouvrir au réseau est un choix explicite :
#   HOTE=0.0.0.0 DJANGO_ALLOWED_HOSTS=mon-serveur.lan ./run.sh prod
set -euo pipefail
cd "$(dirname "$0")"

HOTE="${HOTE:-127.0.0.1}"
PORT="${PORT:-8000}"

if [ ! -f DATAS/DUCKDB/delinquance.duckdb ]; then
    echo "Base DuckDB absente : lancer « .venv/bin/python DATAS/telecharger.py --construire »" >&2
    exit 1
fi

case "${1:-dev}" in
    dev)
        if [ "$HOTE" != "127.0.0.1" ] && [ "$HOTE" != "localhost" ]; then
            echo "Le mode développement (DEBUG) n'écoute que sur 127.0.0.1 : utiliser « ./run.sh prod »." >&2
            exit 1
        fi
        DJANGO_DEBUG=1 exec .venv/bin/python manage.py runserver "$HOTE:$PORT"
        ;;
    prod)
        .venv/bin/python manage.py check --deploy --fail-level ERROR
        .venv/bin/python manage.py collectstatic --noinput -v 0
        exec .venv/bin/gunicorn config.wsgi \
            --bind "$HOTE:$PORT" --workers 2 --threads 4 \
            --timeout 330 --graceful-timeout 30 \
            --limit-request-line 8190 --limit-request-fields 50 \
            --max-requests 1000 --max-requests-jitter 100 \
            --access-logfile -
        ;;
    *)
        echo "Usage : $0 [dev|prod]" >&2
        exit 2
        ;;
esac
