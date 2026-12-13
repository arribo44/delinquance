#!/bin/bash

# Script pour lancer l'explorateur web de la base DuckDB
# Options : --port 8502 (défaut), --host 0.0.0.0 pour un accès depuis le réseau

cd "$(dirname "$0")"

.venv/bin/python EXPLORATEUR/explorateur.py "$@"
