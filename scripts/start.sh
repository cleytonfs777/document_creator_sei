#!/bin/sh
set -eu

PORT="${PORT:-3003}"

if [ ! -f dados/dadosmil.json ] && [ -f dados/dadosmil.example.json ]; then
  cp dados/dadosmil.example.json dados/dadosmil.json
fi
if [ ! -f dados/autoridades.json ] && [ -f dados/autoridades.example.json ]; then
  cp dados/autoridades.example.json dados/autoridades.json
fi

if [ "${KB_BOOTSTRAP_SCHEMA:-false}" = "true" ] && [ -n "${KB_DATABASE_URL:-}" ]; then
  echo "[start] criando schema da base de conhecimento..."
  python -m kb schema || echo "[start] aviso: schema não criado (verifique KB_DATABASE_URL)"
fi

exec uvicorn app.main:app --host 0.0.0.0 --port "$PORT" --workers 1
