"""Busca híbrida (embedding + texto) com cota para normas e comentários do Trello.

A consulta enviada ao modelo fica curta: um embedding só, trechos recortados
e no máximo dois registros por documento ou cartão.
"""

import re

from app.config import get_settings
from kb.db import conectar
from kb.embeddings import embed

_CANDIDATOS = 40
_MAX_POR_FONTE = 2
_MIN_NORMATIVOS = 2
_MAX_ACOMPANHAMENTO = 2
_MAX_TRECHO = 700
_MAX_SEMANTICA = 700
_MAX_TERMOS = 12
_NORMATIVAS = frozenset({"lei", "contrato"})
_MARCADOR = re.compile(
    r"coment[aá]rio|reuni[aã]o|hist[oó]rico de listas|checklist",
    re.IGNORECASE,
)
_TOKEN = re.compile(r"\d{3,}|[0-9A-Za-zÀ-ÿ]{4,}")
_CABECALHO = re.compile(
    r"^(governo do estado|estado de minas|corpo de bombeiros|secretaria\b|"
    r"sei\b|processo\b|documento\b|of[ií]cio\b|despacho\b|"
    r"ao senhor|à senhora|a senhora|excelent[ií]ssim)",
    re.IGNORECASE,
)
_STOP = frozenset(
    """
    para como sobre entre pelo pela pelos pelas este esta esse essa isso
    tambem também mais muito quando onde qual quais desde entre nos nas dos
    das que com sem por uma uns umas seu sua seus suas ele ela eles elas
    foi ser são sao está esta estão estao pelo vossa vosso senhoria
    atenciosamente respeitosamente governo estado minas gerais bombeiros
    militar documento processo oficio ofício despacho número numero data
    assunto atenção atencao informo informamos solicita solicitamos
    """.split()
)
_ROTULO = {
    "trello_card": "Trello",
    "trello_anexo": "anexo do Trello",
    "lei": "legislação",
    "contrato": "contrato",
    "documento": "documentação",
}

_SQL = """
WITH v AS (
    SELECT id, titulo, texto, fonte, fonte_id,
           ROW_NUMBER() OVER (ORDER BY distancia) AS rank
    FROM (
        SELECT id, titulo, texto, fonte, fonte_id, embedding <=> %(emb)s::vector AS distancia
        FROM kb_chunks
        WHERE embedding IS NOT NULL
        ORDER BY embedding <=> %(emb)s::vector
        LIMIT 30
    ) s
),
f AS (
    SELECT id, titulo, texto, fonte, fonte_id,
           ROW_NUMBER() OVER (ORDER BY relevancia DESC) AS rank
    FROM (
        SELECT id, titulo, texto, fonte, fonte_id,
               ts_rank(tsv, websearch_to_tsquery('portuguese', %(consulta)s)) AS relevancia
        FROM kb_chunks
        WHERE tsv @@ websearch_to_tsquery('portuguese', %(consulta)s)
        ORDER BY relevancia DESC
        LIMIT 30
    ) s
)
SELECT
    COALESCE(v.titulo, f.titulo),
    COALESCE(v.texto, f.texto),
    COALESCE(v.fonte, f.fonte),
    COALESCE(v.fonte_id, f.fonte_id),
    (
        COALESCE(1.0 / (60 + v.rank), 0)
        + COALESCE(1.0 / (60 + f.rank), 0)
    )::float8 AS score
FROM v
FULL OUTER JOIN f ON v.id = f.id
ORDER BY score DESC
LIMIT 40
"""

_SQL_VETOR = """
SELECT titulo, texto, fonte, fonte_id,
       (1.0 / (60 + ROW_NUMBER() OVER (ORDER BY embedding <=> %(emb)s::vector)))::float8 AS score
FROM kb_chunks
WHERE embedding IS NOT NULL
ORDER BY embedding <=> %(emb)s::vector
LIMIT 40
"""

_SQL_NORM = """
SELECT titulo, texto, fonte, fonte_id
FROM kb_chunks
WHERE embedding IS NOT NULL AND fonte IN ('lei', 'contrato')
ORDER BY embedding <=> %(emb)s::vector
LIMIT %(limite)s
"""

_SQL_TRELLO = """
SELECT titulo, texto, fonte, fonte_id,
       ts_rank(tsv, websearch_to_tsquery('portuguese', %(consulta)s)) AS relevancia
FROM kb_chunks
WHERE fonte IN ('trello_card', 'trello_anexo')
  AND tsv @@ websearch_to_tsquery('portuguese', %(consulta)s)
ORDER BY relevancia DESC
LIMIT 20
"""


def nucleo_pedido(trecho: str, limite: int = 450) -> str:
    """Tira timbre e linhas curtas em maiúsculas e fica com o miolo do pedido."""
    linhas = []
    for ln in (trecho or "").splitlines():
        s = ln.strip()
        if not s or _CABECALHO.match(s):
            continue
        if len(s) < 40 and s.isupper():
            continue
        linhas.append(s)
    return " ".join(linhas)[:limite].strip()


def termos_or(texto: str, *, extra: str = "", limite: int = _MAX_TERMOS) -> str:
    """Poucos termos ligados por OR, para achar comentário sem exigir a frase inteira."""
    termos = _extrair_termos(texto, limite)
    if len(termos) < limite and extra:
        ja = {t.casefold() for t in termos}
        for termo in _extrair_termos(extra, limite):
            if termo.casefold() in ja:
                continue
            termos.append(termo)
            ja.add(termo.casefold())
            if len(termos) >= limite:
                break
    return " or ".join(termos[:limite])


def preparar_consulta(partes: list[str], trecho: str = "") -> tuple[str, str]:
    """Texto curto para o embedding e termos OR para a busca textual."""
    focados = [p.strip() for p in partes if p and str(p).strip()]
    nucleo = nucleo_pedido(trecho or "")
    semantica = "\n".join(b for b in (*focados, nucleo) if b)[:_MAX_SEMANTICA].strip()
    return semantica, termos_or("\n".join(focados), extra=nucleo)


def encurtar_trecho(texto: str, termos: list[str], limite: int = _MAX_TRECHO) -> str:
    """Recorta o trecho em volta do primeiro termo, em vez de mandar o cartão inteiro."""
    texto = (texto or "").strip()
    if limite <= 0 or len(texto) <= limite:
        return texto
    baixo = texto.casefold()
    posicoes = []
    for termo in termos:
        chave = (termo or "").casefold()
        if len(chave) < 3:
            continue
        achou = baixo.find(chave)
        if achou >= 0:
            posicoes.append(achou)
    if not posicoes:
        return texto[:limite].rstrip()
    inicio = max(0, min(posicoes) - limite // 5)
    recorte = texto[inicio : inicio + limite].strip()
    if inicio > 0:
        recorte = "… " + recorte
    if inicio + limite < len(texto):
        recorte = recorte.rstrip() + " …"
    return recorte


def escolher_acompanhamento(rows: list[dict], n: int = _MAX_ACOMPANHAMENTO) -> list[dict]:
    """Um trecho por cartão, preferindo comentário, reunião ou histórico."""

    def marcado(item: dict) -> bool:
        return bool(_MARCADOR.search(item.get("texto") or ""))

    ordenados = sorted(rows, key=lambda item: (not marcado(item), -float(item.get("score") or 0)))
    escolhidos = []
    vistos: set[str] = set()
    for item in ordenados:
        chave = item.get("fonte_id") or ""
        if chave in vistos:
            continue
        vistos.add(chave)
        escolhidos.append(item)
        if len(escolhidos) >= n:
            break
    return escolhidos


def selecionar(
    hibridos: list[dict],
    normativos: list[dict],
    comentarios: list[dict],
    k: int,
) -> list[dict]:
    """Garante normas e comentários no lote, sem repetir o mesmo trecho."""
    candidatos: list[dict] = []
    vistos: set[tuple] = set()

    def acrescentar(item: dict) -> None:
        chave = (
            item.get("fonte") or "",
            item.get("fonte_id") or "",
            (item.get("texto") or "")[:80],
        )
        if chave in vistos:
            return
        vistos.add(chave)
        candidatos.append(item)

    for item in normativos:
        acrescentar(item)
    for item in comentarios:
        acrescentar(item)
    for item in hibridos:
        acrescentar(item)
    return _diversificar(candidatos, k)


def buscar(consulta: str, k: int, *, fts: str | None = None) -> list[dict]:
    consulta = (consulta or "").strip()
    if not consulta or k <= 0:
        return []
    texto_fts = consulta if fts is None else (fts or "").strip()
    vetor = embed([consulta])[0]
    with conectar() as conn:
        hibridos = _linhas(conn.execute(_sql_hibrido(texto_fts), _params(vetor, texto_fts)).fetchall())
        normativos = [
            {
                "titulo": titulo or "",
                "texto": texto or "",
                "fonte": fonte or "",
                "fonte_id": fonte_id or "",
                "score": 0.025,
            }
            for titulo, texto, fonte, fonte_id in conn.execute(
                _SQL_NORM, {"emb": vetor, "limite": _MIN_NORMATIVOS}
            ).fetchall()
        ]
        comentarios = _acompanhamento_sql(conn, texto_fts)
    selecionados = selecionar(hibridos, normativos, comentarios, k)
    termos = _termos_de(texto_fts)
    for item in selecionados:
        item["texto"] = encurtar_trecho(item["texto"], termos)
    return selecionados


def consultar_demanda(partes: list[str], trecho: str, k: int) -> tuple[str, list[dict]]:
    """Busca a base para uma demanda e devolve o contexto curto e as fontes citáveis."""
    semantica, fts = preparar_consulta(partes, trecho)
    if not semantica:
        return "", []
    resultados = buscar(semantica, k, fts=fts)
    contexto = formatar_contexto(resultados)
    fontes: list[dict] = []
    vistos: set[str] = set()
    for n, item in enumerate(resultados, start=1):
        titulo = item.get("titulo") or ""
        if not titulo or titulo in vistos or f"[{n}] {titulo}" not in contexto:
            continue
        vistos.add(titulo)
        fontes.append({"titulo": titulo, "fonte": item.get("fonte") or ""})
    if resultados:
        contagem: dict[str, int] = {}
        for item in resultados:
            fonte = item.get("fonte") or "?"
            contagem[fonte] = contagem.get(fonte, 0) + 1
        resumo = ", ".join(f"{fonte}={qtd}" for fonte, qtd in contagem.items())
        print(f"[DEBUG][kb] {len(resultados)} trecho(s): {resumo}", flush=True)
    return contexto, fontes


def _extrair_termos(texto: str, limite: int) -> list[str]:
    termos: list[str] = []
    vistos: set[str] = set()
    for tok in _TOKEN.findall(texto or ""):
        chave = tok.casefold()
        if chave in _STOP or chave in vistos:
            continue
        vistos.add(chave)
        termos.append(tok)
        if len(termos) >= limite:
            break
    return termos


def _termos_de(texto_fts: str) -> list[str]:
    if " or " in (texto_fts or ""):
        return [p.strip() for p in texto_fts.split(" or ") if p.strip()]
    return _extrair_termos(texto_fts, _MAX_TERMOS)


def _sql_hibrido(texto_fts: str) -> str:
    return _SQL if texto_fts else _SQL_VETOR


def _params(vetor, texto_fts: str) -> dict:
    params = {"emb": vetor}
    if texto_fts:
        params["consulta"] = texto_fts
    return params


def _linhas(rows) -> list[dict]:
    return [
        {
            "titulo": titulo or "",
            "texto": texto or "",
            "fonte": fonte or "",
            "fonte_id": fonte_id or "",
            "score": float(score),
        }
        for titulo, texto, fonte, fonte_id, score in rows
    ]


def _acompanhamento_sql(conn, texto_fts: str) -> list[dict]:
    if not texto_fts:
        return []
    rows = conn.execute(_SQL_TRELLO, {"consulta": texto_fts}).fetchall()
    itens = [
        {
            "titulo": titulo or "",
            "texto": texto or "",
            "fonte": fonte or "",
            "fonte_id": fonte_id or "",
            "score": float(relevancia or 0),
        }
        for titulo, texto, fonte, fonte_id, relevancia in rows
    ]
    return escolher_acompanhamento(itens)


def _diversificar(candidatos: list[dict], k: int) -> list[dict]:
    por_id: dict[str, int] = {}
    filtrados = []
    for ordem, item in enumerate(candidatos[:_CANDIDATOS]):
        chave = item["fonte_id"]
        if por_id.get(chave, 0) >= _MAX_POR_FONTE:
            continue
        por_id[chave] = por_id.get(chave, 0) + 1
        filtrados.append((ordem, item))

    normativos = [par for par in filtrados if par[1]["fonte"] in _NORMATIVAS]
    reservar = min(_MIN_NORMATIVOS, len(normativos), k)
    reserva = normativos[:reservar]
    reservados = {id(par[1]) for par in reserva}
    resto = [par for par in filtrados if id(par[1]) not in reservados]
    finais = reserva + resto[: k - reservar]
    finais.sort(key=lambda par: (-par[1]["score"], par[0]))
    return [
        {
            "titulo": item["titulo"],
            "texto": item["texto"],
            "fonte": item["fonte"],
            "score": item["score"],
        }
        for _, item in finais
    ]


def formatar_contexto(resultados: list[dict], max_chars: int | None = None) -> str:
    if max_chars is None:
        max_chars = get_settings().kb_max_caracteres
    if max_chars <= 0:
        return ""
    blocos: list[str] = []
    usado = 0
    for n, item in enumerate(resultados, start=1):
        rotulo = _ROTULO.get(item.get("fonte") or "", "")
        sufixo = f" ({rotulo})" if rotulo else ""
        bloco = f"[{n}] {item.get('titulo') or ''}{sufixo}\n{item.get('texto') or ''}"
        separador = 2 if blocos else 0
        if usado + separador >= max_chars:
            break
        cabe = max_chars - usado - separador
        if len(bloco) > cabe:
            bloco = bloco[:cabe].rstrip()
            if bloco:
                blocos.append(bloco)
            break
        blocos.append(bloco)
        usado += separador + len(bloco)
    return "\n\n".join(blocos)
