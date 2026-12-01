"""Indexa PDFs, .docx e .txt de KB_DOCS_DIR na base de conhecimento."""

import hashlib
import re
from io import BytesIO
from pathlib import Path

from docx import Document
from pypdf import PdfReader

from app.config import get_settings
from app.extratores import texto_imagem
from kb.chunking import dividir
from kb.db import apagar_fonte, hash_existente, inserir_chunks
from kb.embeddings import embed

_EXTENSOES = {".pdf", ".docx", ".txt"}
_MAX = 3000
_ARTIGO = re.compile(r"^\s*Art\.\s*(\d+)", re.MULTILINE)
_CLAUSULA = re.compile(r"^\s*CL[AÁ]USULA\s+\S+", re.MULTILINE)
_MARCADOR_SOZINHO = re.compile(r"^(?:Art\.|CL[AÁ]USULA)$")
_ROTULO_CLAUSULA = re.compile(r"CL[AÁ]USULA\s+(.+)", re.IGNORECASE)

_ocr_ok: bool | None = None


def indexar() -> None:
    raiz = Path(get_settings().kb_docs_dir)
    if not raiz.is_dir():
        raise SystemExit(f"KB_DOCS_DIR não encontrado: {raiz}")
    arquivos = sorted(
        p for p in raiz.rglob("*") if p.is_file() and p.suffix.lower() in _EXTENSOES
    )
    ignorados: list[str] = []
    for path in arquivos:
        try:
            _indexar_arquivo(raiz, path)
        except Exception as e:
            rel = path.relative_to(raiz).as_posix()
            detalhe = str(e).strip() or type(e).__name__
            print(f"[docs] arquivo ignorado: {rel} ({detalhe})", flush=True)
            ignorados.append(f"{rel} ({detalhe})")
    _relatar_ignorados(ignorados)


def _indexar_arquivo(raiz: Path, path: Path) -> None:
    rel = path.relative_to(raiz).as_posix()
    fonte = _classificar(rel)
    conteudo = path.read_bytes()
    digest = hashlib.sha256(conteudo).hexdigest()
    if hash_existente(fonte, rel) == digest:
        print(f"[docs] {fonte} | {rel} | sem mudança", flush=True)
        return

    texto, aviso = _ler(path.suffix.lower(), conteudo)
    if not texto:
        print(f"[docs] {fonte} | {rel} | {aviso}", flush=True)
        return

    pecas = _fatiar(fonte, path.name, texto)
    if not pecas:
        print(f"[docs] {fonte} | {rel} | sem texto", flush=True)
        return

    vetores = embed([pedaco for _, pedaco, _, _ in pecas])
    chunks = []
    for (titulo, pedaco, artigo, clausula), vetor in zip(pecas, vetores):
        chunks.append(
            {
                "fonte": fonte,
                "fonte_id": rel,
                "titulo": titulo,
                "texto": pedaco,
                "metadados": {
                    "arquivo": rel,
                    "tipo": fonte,
                    "artigo": artigo,
                    "clausula": clausula,
                },
                "content_hash": digest,
                "embedding": vetor,
            }
        )
    apagar_fonte(fonte, rel)
    inserir_chunks(chunks)
    print(f"[docs] {fonte} | {rel} | {len(chunks)} trechos", flush=True)


def _relatar_ignorados(itens: list[str]) -> None:
    if not itens:
        print("[docs] ignorados: nenhum", flush=True)
        return
    print(f"[docs] ignorados ({len(itens)}):", flush=True)
    for item in itens:
        print(f"[docs] - {item}", flush=True)


def _classificar(rel: str) -> str:
    pasta = Path(rel).parts[0].casefold() if "/" in rel or "\\" in rel else ""
    if pasta == "legislacao":
        return "lei"
    if pasta == "contratos":
        return "contrato"
    return "documento"


def _ler(ext: str, conteudo: bytes) -> tuple[str, str]:
    if ext == ".pdf":
        texto = _normalizar(_texto_pdf(conteudo))
        if texto:
            return texto, ""
        if not _ocr_disponivel():
            return "", "sem texto (OCR indisponível)"
        ocr = _normalizar(_ocr_pdf(conteudo))
        if not ocr:
            return "", "sem texto"
        return ocr, ""
    if ext == ".docx":
        texto = _normalizar(_texto_docx(conteudo))
    else:
        texto = _normalizar(_texto_txt(conteudo))
    if not texto:
        return "", "sem texto"
    return texto, ""


def _abrir_pdf(conteudo: bytes, *, strict: bool | None = None) -> PdfReader:
    if strict is None:
        return PdfReader(BytesIO(conteudo))
    return PdfReader(BytesIO(conteudo), strict=strict)


def _texto_pdf(conteudo: bytes) -> str:
    try:
        leitor = _abrir_pdf(conteudo)
        return _texto_paginas(leitor)
    except Exception:
        leitor = _abrir_pdf(conteudo, strict=False)
        return _texto_paginas(leitor)


def _texto_paginas(leitor: PdfReader) -> str:
    return "\n".join((pagina.extract_text() or "") for pagina in leitor.pages)


def _ocr_disponivel() -> bool:
    global _ocr_ok
    if _ocr_ok is None:
        try:
            import pytesseract

            pytesseract.get_tesseract_version()
            _ocr_ok = True
        except Exception:
            _ocr_ok = False
    return _ocr_ok


def _ocr_pdf(conteudo: bytes) -> str:
    try:
        leitor = _abrir_pdf(conteudo)
    except Exception:
        leitor = _abrir_pdf(conteudo, strict=False)
    partes = []
    for pagina in leitor.pages:
        try:
            imagens = list(pagina.images)
        except Exception:
            continue
        for imagem in imagens:
            data = getattr(imagem, "data", b"") or b""
            if not data:
                continue
            texto = texto_imagem(data).strip()
            if texto and not texto.startswith("[imagem:"):
                partes.append(texto)
    return "\n\n".join(partes)


def _texto_docx(conteudo: bytes) -> str:
    doc = Document(BytesIO(conteudo))
    partes = [p.text.strip() for p in doc.paragraphs if p.text and p.text.strip()]
    for tabela in doc.tables:
        for linha in tabela.rows:
            celulas = [c.text.strip() for c in linha.cells if c.text and c.text.strip()]
            if celulas:
                partes.append(" | ".join(celulas))
    return "\n".join(partes)


def _texto_txt(conteudo: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return conteudo.decode(encoding)
        except UnicodeDecodeError:
            continue
    return conteudo.decode("utf-8", errors="replace")


def _normalizar(texto: str) -> str:
    texto = texto.replace("\r\n", "\n").replace("\r", "\n").replace("\u00a0", " ")
    linhas = [re.sub(r"[ \t]+", " ", ln).strip() for ln in texto.split("\n")]
    juntas: list[str] = []
    for ln in linhas:
        if not ln:
            if juntas and juntas[-1] != "":
                juntas.append("")
            continue
        if juntas and juntas[-1] and _MARCADOR_SOZINHO.fullmatch(juntas[-1]):
            juntas[-1] = f"{juntas[-1]} {ln}"
            continue
        if " " not in ln and juntas and juntas[-1] and not _MARCADOR_SOZINHO.fullmatch(ln):
            juntas[-1] = f"{juntas[-1]} {ln}"
            continue
        juntas.append(ln)
    texto = re.sub(r"[ \t]{2,}", " ", "\n".join(juntas))
    texto = re.sub(r"\n{3,}", "\n\n", texto)
    return texto.strip()


def _fatiar(fonte: str, nome: str, texto: str) -> list[tuple[str, str, str | None, str | None]]:
    if fonte == "lei":
        return _fatiar_marcadores(texto, _ARTIGO, nome, "artigo")
    if fonte == "contrato":
        return _fatiar_marcadores(texto, _CLAUSULA, nome, "clausula")
    return _aplicar(nome, texto, None, None, dividir_sempre=True)


def _fatiar_marcadores(texto, padrao, nome, tipo_marca) -> list[tuple[str, str, str | None, str | None]]:
    marcas = list(padrao.finditer(texto))
    if not marcas:
        return _aplicar(nome, texto, None, None, dividir_sempre=True)

    pecas: list[tuple[str, str, str | None, str | None]] = []
    if marcas[0].start() > 0:
        pecas.extend(_aplicar(nome, texto[: marcas[0].start()], None, None))
    for i, marca in enumerate(marcas):
        fim = marcas[i + 1].start() if i + 1 < len(marcas) else len(texto)
        trecho = texto[marca.start() : fim]
        if tipo_marca == "artigo":
            rotulo = f"Art. {marca.group(1)}"
            pecas.extend(_aplicar(f"{nome}, {rotulo}", trecho, rotulo, None))
        else:
            rotulo = _rotulo_clausula(trecho)
            pecas.extend(_aplicar(f"{nome}, {rotulo}", trecho, None, rotulo))
    return pecas


def _rotulo_clausula(trecho: str) -> str:
    primeira = trecho.lstrip().splitlines()[0]
    achado = _ROTULO_CLAUSULA.match(primeira.strip())
    if not achado:
        return "Cláusula"
    resto = re.split(r"\s*[–—-]\s*", achado.group(1), maxsplit=1)[0].strip()
    resto = re.sub(r"\s+", " ", resto).strip(" .")
    return f"Cláusula {resto}" if resto else "Cláusula"


def _aplicar(
    titulo, texto, artigo, clausula, dividir_sempre: bool = False
) -> list[tuple[str, str, str | None, str | None]]:
    texto = texto.strip()
    if not texto:
        return []
    if dividir_sempre or len(texto) > _MAX:
        return [(titulo, pedaco, artigo, clausula) for pedaco in dividir(texto, max_chars=_MAX)]
    return [(titulo, texto, artigo, clausula)]
