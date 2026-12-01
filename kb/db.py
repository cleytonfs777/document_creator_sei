"""Conexão e schema da base de conhecimento (Postgres + pgvector)."""

import psycopg
from pgvector.psycopg import register_vector
from psycopg.types.json import Json

from app.config import get_settings

_TABELA = """
CREATE TABLE IF NOT EXISTS kb_chunks (
    id bigserial PRIMARY KEY,
    fonte text,
    fonte_id text,
    titulo text,
    texto text,
    metadados jsonb,
    content_hash text,
    embedding vector(1536),
    tsv tsvector GENERATED ALWAYS AS (
        to_tsvector('portuguese', titulo || ' ' || texto)
    ) STORED,
    atualizado_em timestamptz DEFAULT now()
)
"""

_INDICE_HNSW = """
CREATE INDEX IF NOT EXISTS kb_chunks_embedding_hnsw
ON kb_chunks USING hnsw (embedding vector_cosine_ops)
"""

_INDICE_TSV = """
CREATE INDEX IF NOT EXISTS kb_chunks_tsv_gin
ON kb_chunks USING gin (tsv)
"""

_INDICE_FONTE = """
CREATE INDEX IF NOT EXISTS kb_chunks_fonte_idx
ON kb_chunks (fonte, fonte_id)
"""

_INSERT = """
INSERT INTO kb_chunks (fonte, fonte_id, titulo, texto, metadados, content_hash, embedding)
VALUES (%s, %s, %s, %s, %s, %s, %s)
"""


def _url() -> str:
    url = get_settings().kb_database_url.strip()
    if not url:
        raise RuntimeError("KB_DATABASE_URL não configurada")
    return url


def conectar() -> psycopg.Connection:
    conn = psycopg.connect(_url())
    register_vector(conn)
    return conn


def criar_schema() -> None:
    with psycopg.connect(_url(), autocommit=True) as conn:
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
    with conectar() as conn:
        conn.execute(_TABELA)
        conn.execute(_INDICE_HNSW)
        conn.execute(_INDICE_TSV)
        conn.execute(_INDICE_FONTE)


def apagar_fonte(fonte: str, fonte_id: str) -> None:
    with conectar() as conn:
        conn.execute(
            "DELETE FROM kb_chunks WHERE fonte = %s AND fonte_id = %s",
            (fonte, fonte_id),
        )


def _limpar(s: str) -> str:
    return s.replace("\x00", "").encode("utf-8", "ignore").decode("utf-8")


def _limpar_json(valor):
    if isinstance(valor, str):
        return _limpar(valor)
    if isinstance(valor, dict):
        return {chave: _limpar_json(item) for chave, item in valor.items()}
    if isinstance(valor, list):
        return [_limpar_json(item) for item in valor]
    return valor


def inserir_chunks(chunks: list[dict]) -> None:
    if not chunks:
        return
    registros = []
    for c in chunks:
        original = c.get("texto") or ""
        texto = _limpar(original)
        registros.append(
            {
                "fonte": c["fonte"],
                "fonte_id": _limpar(c.get("fonte_id") or ""),
                "titulo": _limpar(c.get("titulo") or ""),
                "texto": texto,
                "metadados": Json(_limpar_json(c.get("metadados"))),
                "content_hash": c.get("content_hash"),
                "embedding": c.get("embedding"),
                "recalcular": texto != original and bool(texto),
                "esvaziar": texto != original and not texto,
            }
        )
    pendentes = [i for i, item in enumerate(registros) if item["recalcular"]]
    if pendentes:
        from kb.embeddings import embed

        vetores = embed([registros[i]["texto"] for i in pendentes])
        for indice, vetor in zip(pendentes, vetores):
            registros[indice]["embedding"] = vetor
    linhas = [
        (
            item["fonte"],
            item["fonte_id"],
            item["titulo"],
            item["texto"],
            item["metadados"],
            item["content_hash"],
            None if item["esvaziar"] else item["embedding"],
        )
        for item in registros
    ]
    with conectar() as conn:
        with conn.cursor() as cur:
            cur.executemany(_INSERT, linhas)


def hash_existente(fonte: str, fonte_id: str) -> str | None:
    with conectar() as conn:
        row = conn.execute(
            """
            SELECT content_hash FROM kb_chunks
            WHERE fonte = %s AND fonte_id = %s
            LIMIT 1
            """,
            (fonte, fonte_id),
        ).fetchone()
    return row[0] if row else None
