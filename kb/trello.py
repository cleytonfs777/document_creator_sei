"""Indexa cartões do Trello na base de conhecimento."""

import hashlib
from datetime import datetime, timezone
from io import BytesIO

import requests
from docx import Document
from openpyxl import load_workbook

from app.config import get_settings
from app.extratores import extrair_texto_anexo
from kb.chunking import dividir
from kb.db import apagar_fonte, hash_existente, inserir_chunks
from kb.embeddings import embed

API = "https://api.trello.com/1"
MAX_ANEXO = 20 * 1024 * 1024
_EXT_IMAGEM = {".png", ".jpg", ".jpeg", ".gif", ".tif", ".tiff", ".bmp", ".webp"}


def trello_get(url, params):
    r = requests.get(url, params=params, timeout=60)
    r.raise_for_status()
    return r.json()


def indexar(limite: int | None = None) -> None:
    s = get_settings()
    key, token = s.trello_api_key, s.trello_token
    if not key or not token:
        raise SystemExit("TRELLO_API_KEY e TRELLO_TOKEN precisam estar definidos no .env")
    nomes = [n.strip() for n in s.trello_boards.split(",") if n.strip()]
    if not nomes:
        raise SystemExit("TRELLO_BOARDS vazio")

    processados = 0
    ignorados: list[str] = []
    for board, board_id in _quadros(nomes, key, token):
        if limite is not None and processados >= limite:
            break
        listas = _listas(board_id, key, token)
        cards = _cards(board_id, key, token)
        acoes = _acoes_por_card(board_id, key, token)
        for card in cards:
            if limite is not None and processados >= limite:
                break
            _indexar_card(board, listas, card, acoes.get(card.get("id"), []), key, token, ignorados)
            processados += 1
    _relatar_ignorados("[trello]", ignorados)


def _quadros(nomes: list[str], key: str, token: str) -> list[tuple[str, str]]:
    boards = trello_get(
        f"{API}/members/me/boards",
        {"key": key, "token": token, "fields": "name"},
    )
    por_nome: dict[str, str] = {}
    for board in boards:
        por_nome.setdefault(board.get("name"), board["id"])
    achados = []
    for nome in nomes:
        if nome not in por_nome:
            raise SystemExit(f'Board "{nome}" não encontrado.')
        achados.append((nome, por_nome[nome]))
    return achados


def _listas(board_id: str, key: str, token: str) -> dict[str, str]:
    listas = trello_get(
        f"{API}/boards/{board_id}/lists",
        {"key": key, "token": token, "filter": "all"},
    )
    return {lst["id"]: lst.get("name") or "" for lst in listas}


def _cards(board_id: str, key: str, token: str) -> list[dict]:
    return trello_get(
        f"{API}/boards/{board_id}/cards",
        {
            "key": key,
            "token": token,
            "filter": "all",
            "attachments": "true",
            "checklists": "all",
            "customFieldItems": "true",
            "members": "true",
            "fields": "all",
        },
    )


def _acoes_por_card(board_id: str, key: str, token: str) -> dict[str, list[dict]]:
    acoes: list[dict] = []
    antes = None
    vistos: set[str] = set()
    while True:
        params = {
            "key": key,
            "token": token,
            "filter": "commentCard,updateCard:idList,createCard",
            "limit": 1000,
        }
        if antes:
            params["before"] = antes
        pagina = trello_get(f"{API}/boards/{board_id}/actions", params)
        if not pagina:
            break
        novo = False
        for acao in pagina:
            identificador = acao.get("id")
            if not identificador or identificador in vistos:
                continue
            vistos.add(identificador)
            acoes.append(acao)
            novo = True
        if not novo or len(pagina) < 1000:
            break
        antes = pagina[-1].get("id")
        if not antes:
            break

    grupos: dict[str, list[dict]] = {}
    for acao in acoes:
        card_id = ((acao.get("data") or {}).get("card") or {}).get("id")
        if card_id:
            grupos.setdefault(card_id, []).append(acao)
    return grupos


def _indexar_card(
    board: str,
    listas: dict[str, str],
    card: dict,
    acoes: list[dict],
    key: str,
    token: str,
    ignorados: list[str],
) -> None:
    card_id = card.get("id") or ""
    titulo = (card.get("name") or "").strip() or "(sem título)"
    if not card_id:
        print(f'[trello] {board} | "{titulo}" | sem id', flush=True)
        return

    lista = listas.get(card.get("idList") or "", "—")
    markdown = markdown_do_card(board, listas, card, acoes)
    digest = _content_hash(markdown, card.get("attachments") or [])
    if hash_existente("trello_card", card_id) == digest:
        print(f'[trello] {board} | "{titulo}" | sem mudança', flush=True)
        return

    meta = {
        "board": board,
        "lista": lista,
        "labels": _nomes_labels(card),
        "due": card.get("due"),
        "url": card.get("url") or "",
    }
    chunks = _montar_chunks(
        card_id, titulo, markdown, _textos_anexos(card, key, token, ignorados), meta, digest
    )
    apagar_fonte("trello_card", card_id)
    apagar_fonte("trello_anexo", card_id)
    inserir_chunks(chunks)
    print(f'[trello] {board} | "{titulo}" | {len(chunks)} trechos', flush=True)


def markdown_do_card(board: str, listas: dict[str, str], card: dict, acoes: list[dict]) -> str:
    titulo = (card.get("name") or "").strip() or "(sem título)"
    lista = listas.get(card.get("idList") or "", "—")
    labels = ", ".join(_nomes_labels(card)) or "—"
    membros = ", ".join(_nomes_membros(card)) or "—"
    linhas = [
        f"# {titulo}",
        "",
        f"- Board: {board}",
        f"- Lista: {lista}",
        f"- Labels: {labels}",
        f"- Criação: {_criacao_do_id(card.get('id') or '') or '—'}",
        f"- Início: {card.get('start') or '—'}",
        f"- Prazo: {card.get('due') or '—'}",
        f"- Prazo concluído: {'sim' if card.get('dueComplete') else 'não'}",
        f"- Última atividade: {card.get('dateLastActivity') or '—'}",
        f"- Membros: {membros}",
        f"- Arquivado: {'sim' if card.get('closed') else 'não'}",
        "",
        "## Descrição",
        "",
        (card.get("desc") or "").strip() or "—",
    ]
    checks = _linhas_checklists(card)
    if checks:
        linhas += ["", "## Checklists", "", *checks]
    comentarios = _linhas_comentarios(acoes)
    if comentarios:
        linhas += ["", "## Comentários", "", *comentarios]
    historico = _linhas_historico(acoes, listas)
    if historico:
        linhas += ["", "## Histórico de listas", "", *historico]
    anexos = _linhas_anexos(card)
    if anexos:
        linhas += ["", "## Anexos", "", *anexos]
    return "\n".join(linhas).strip() + "\n"


def _content_hash(markdown: str, anexos: list[dict]) -> str:
    ids = sorted(a["id"] for a in anexos if a.get("id"))
    bruto = markdown + "\n" + "\n".join(ids)
    return hashlib.sha256(bruto.encode("utf-8")).hexdigest()


def _montar_chunks(card_id, titulo, markdown, anexos_texto, meta, digest) -> list[dict]:
    pares = [("trello_card", titulo, markdown)]
    for nome, texto in anexos_texto:
        pares.append(("trello_anexo", f"[Anexo] {nome} — [Card] {titulo}", texto))
    planos = []
    for fonte, tit, texto in pares:
        for pedaco in dividir(texto):
            planos.append((fonte, tit, pedaco))
    if not planos:
        return []
    vetores = embed([pedaco for _, _, pedaco in planos])
    return [
        {
            "fonte": fonte,
            "fonte_id": card_id,
            "titulo": tit,
            "texto": pedaco,
            "metadados": meta,
            "content_hash": digest,
            "embedding": vetor,
        }
        for (fonte, tit, pedaco), vetor in zip(planos, vetores)
    ]


def _textos_anexos(card: dict, key: str, token: str, ignorados: list[str]) -> list[tuple[str, str]]:
    textos = []
    for anexo in card.get("attachments") or []:
        nome = (anexo.get("name") or "anexo").strip()
        try:
            if not anexo.get("isUpload"):
                continue
            tipo = _tipo_arquivo(anexo)
            if not tipo or _tamanho(anexo) > MAX_ANEXO:
                continue
            url = anexo.get("url")
            if not url:
                continue
            conteudo = _baixar(url, key, token)
            if not conteudo:
                continue
            texto = _extrair(conteudo, tipo, anexo.get("mimeType") or "").strip()
            if not texto or texto.startswith("[tipo de anexo não suportado"):
                continue
            textos.append((nome, texto))
        except Exception as e:
            tipo_erro = type(e).__name__
            print(f"[trello] anexo ignorado: {nome} ({tipo_erro})", flush=True)
            ignorados.append(f"{nome} ({tipo_erro})")
    return textos


def _baixar(url: str, key: str, token: str) -> bytes | None:
    headers = {"Authorization": f'OAuth oauth_consumer_key="{key}", oauth_token="{token}"'}
    try:
        with requests.get(url, headers=headers, timeout=120, stream=True) as resp:
            resp.raise_for_status()
            if int(resp.headers.get("Content-Length") or 0) > MAX_ANEXO:
                return None
            partes: list[bytes] = []
            total = 0
            for bloco in resp.iter_content(chunk_size=256 * 1024):
                if not bloco:
                    continue
                total += len(bloco)
                if total > MAX_ANEXO:
                    return None
                partes.append(bloco)
            return b"".join(partes)
    except requests.RequestException:
        return None


def _tipo_arquivo(anexo: dict) -> str | None:
    nome = (anexo.get("name") or "").lower()
    mime = (anexo.get("mimeType") or "").lower()
    ext = f".{nome.rsplit('.', 1)[-1]}" if "." in nome else ""
    if ext == ".pdf" or mime == "application/pdf":
        return "pdf"
    if ext in _EXT_IMAGEM or mime.startswith("image/"):
        return "imagem"
    if ext == ".docx" or "wordprocessingml" in mime:
        return "docx"
    if ext == ".xlsx" or mime == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet":
        return "xlsx"
    if ext in {".txt", ".csv"} or mime in {"text/plain", "text/csv"}:
        return "texto"
    return None


def _extrair(conteudo: bytes, tipo: str, mime: str) -> str:
    if tipo in ("pdf", "imagem"):
        return extrair_texto_anexo(conteudo, mime)
    if tipo == "docx":
        return _texto_docx(conteudo)
    if tipo == "xlsx":
        return _texto_xlsx(conteudo)
    return _texto_plano(conteudo)


def _texto_docx(conteudo: bytes) -> str:
    doc = Document(BytesIO(conteudo))
    partes = [p.text.strip() for p in doc.paragraphs if p.text and p.text.strip()]
    for tabela in doc.tables:
        for linha in tabela.rows:
            celulas = [c.text.strip() for c in linha.cells if c.text and c.text.strip()]
            if celulas:
                partes.append(" | ".join(celulas))
    return "\n".join(partes)


def _texto_xlsx(conteudo: bytes) -> str:
    livro = load_workbook(BytesIO(conteudo), read_only=True, data_only=True)
    try:
        linhas = []
        for nome in livro.sheetnames:
            linhas.append(f"# {nome}")
            for row in livro[nome].iter_rows(values_only=True):
                celulas = [str(c).strip() for c in row if c is not None and str(c).strip()]
                if celulas:
                    linhas.append(" | ".join(celulas))
        return "\n".join(linhas)
    finally:
        livro.close()


def _texto_plano(conteudo: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return conteudo.decode(encoding)
        except UnicodeDecodeError:
            continue
    return conteudo.decode("utf-8", errors="replace")


def _tamanho(anexo: dict) -> int:
    try:
        return int(anexo.get("bytes") or 0)
    except (TypeError, ValueError):
        return 0


def _criacao_do_id(card_id: str) -> str:
    try:
        instante = datetime.fromtimestamp(int(card_id[:8], 16), tz=timezone.utc)
    except (TypeError, ValueError):
        return ""
    return instante.strftime("%Y-%m-%dT%H:%M:%SZ")


def _nomes_labels(card: dict) -> list[str]:
    nomes = []
    for lbl in card.get("labels") or []:
        nome = (lbl.get("name") or "").strip() or (lbl.get("color") or "")
        if nome:
            nomes.append(nome)
    return nomes


def _nomes_membros(card: dict) -> list[str]:
    nomes = []
    for membro in card.get("members") or []:
        if isinstance(membro, str):
            nomes.append(membro)
            continue
        nome = (membro or {}).get("fullName") or (membro or {}).get("username") or ""
        if nome:
            nomes.append(nome)
    return nomes


def _linhas_checklists(card: dict) -> list[str]:
    linhas = []
    checks = sorted(card.get("checklists") or [], key=lambda c: c.get("pos") or 0)
    for check in checks:
        linhas.append(f"### {(check.get('name') or 'Checklist').strip()}")
        itens = sorted(check.get("checkItems") or [], key=lambda i: i.get("pos") or 0)
        for item in itens:
            marca = "[x]" if item.get("state") == "complete" else "[ ]"
            linhas.append(f"- {marca} {(item.get('name') or '').strip()}")
        linhas.append("")
    return linhas


def _linhas_comentarios(acoes: list[dict]) -> list[str]:
    itens = sorted(
        (a for a in acoes if a.get("type") == "commentCard"),
        key=lambda a: a.get("date") or "",
    )
    linhas = []
    for acao in itens:
        autor = (acao.get("memberCreator") or {}).get("fullName") or (acao.get("memberCreator") or {}).get("username") or "—"
        texto = ((acao.get("data") or {}).get("text") or "").strip()
        linhas.append(f"- {acao.get('date') or ''} — {autor}: {texto}")
    return linhas


def _linhas_historico(acoes: list[dict], listas: dict[str, str]) -> list[str]:
    linhas = []
    itens = sorted(acoes, key=lambda a: a.get("date") or "")
    for acao in itens:
        dados = acao.get("data") or {}
        data = acao.get("date") or ""
        if acao.get("type") == "createCard":
            info = dados.get("list") or {}
            lista = info.get("name") or listas.get(info.get("id") or "", "—")
            linhas.append(f"- {data} — criado em {lista}")
        elif acao.get("type") == "updateCard":
            antes = (dados.get("listBefore") or {}).get("name")
            depois = (dados.get("listAfter") or {}).get("name")
            if not antes:
                antes = listas.get((dados.get("old") or {}).get("idList") or "", "—")
            if not depois:
                depois = listas.get((dados.get("card") or {}).get("idList") or "", "—")
            if not (dados.get("listBefore") or dados.get("listAfter") or (dados.get("old") or {}).get("idList")):
                continue
            linhas.append(f"- {data} — {antes or '—'} → {depois or '—'}")
    return linhas


def _relatar_ignorados(prefixo: str, itens: list[str]) -> None:
    if not itens:
        print(f"{prefixo} ignorados: nenhum", flush=True)
        return
    print(f"{prefixo} ignorados ({len(itens)}):", flush=True)
    for item in itens:
        print(f"{prefixo} - {item}", flush=True)


def _linhas_anexos(card: dict) -> list[str]:
    linhas = []
    for anexo in card.get("attachments") or []:
        nome = (anexo.get("name") or "anexo").strip()
        linhas.append(f"- {nome}: {anexo.get('url') or ''}")
    return linhas
