"""Divisão de texto em pedaços, preferindo limite de parágrafo."""


def dividir(texto: str, max_chars: int = 3000, overlap: int = 200) -> list[str]:
    texto = (texto or "").replace("\r\n", "\n").strip()
    if not texto:
        return []
    if max_chars < 1:
        raise ValueError("max_chars deve ser positivo")
    overlap = max(0, min(overlap, max_chars - 1))
    if len(texto) <= max_chars:
        return [texto]

    chunks: list[str] = []
    buffer = ""
    for paragrafo in _paragrafos(texto):
        if len(paragrafo) > max_chars:
            if buffer and not _ja_no_ultimo(chunks, buffer):
                chunks.append(buffer)
            buffer = ""
            fatias = _fatiar(paragrafo, max_chars, overlap)
            if chunks and fatias:
                cauda = _cauda(chunks[-1], overlap)
                combinado = f"{cauda}\n\n{fatias[0]}".strip() if cauda else fatias[0]
                if cauda and len(combinado) <= max_chars:
                    fatias[0] = combinado
            chunks.extend(fatias)
            buffer = _cauda(chunks[-1], overlap) if chunks else ""
            continue

        proposto = f"{buffer}\n\n{paragrafo}".strip() if buffer else paragrafo
        if len(proposto) <= max_chars:
            buffer = proposto
            continue

        if buffer and not _ja_no_ultimo(chunks, buffer):
            chunks.append(buffer)
            cauda = _cauda(buffer, overlap)
        else:
            cauda = buffer
        proposto = f"{cauda}\n\n{paragrafo}".strip() if cauda else paragrafo
        buffer = proposto if len(proposto) <= max_chars else paragrafo

    if buffer and not _ja_no_ultimo(chunks, buffer):
        chunks.append(buffer)
    return chunks


def _paragrafos(texto: str) -> list[str]:
    return [p.strip() for p in texto.split("\n\n") if p.strip()]


def _cauda(texto: str, overlap: int) -> str:
    if overlap <= 0 or not texto:
        return ""
    cauda = texto[-overlap:]
    corte = cauda.find(" ")
    if 0 < corte < len(cauda) - 1:
        cauda = cauda[corte + 1 :]
    return cauda.lstrip()


def _ja_no_ultimo(chunks: list[str], buffer: str) -> bool:
    return bool(chunks) and chunks[-1].endswith(buffer)


def _fatiar(texto: str, max_chars: int, overlap: int) -> list[str]:
    fatias: list[str] = []
    inicio = 0
    n = len(texto)
    while inicio < n:
        fim = min(inicio + max_chars, n)
        if fim < n:
            quebra = texto.rfind("\n", inicio + 1, fim)
            if quebra <= inicio:
                quebra = texto.rfind(" ", inicio + 1, fim)
            if quebra > inicio:
                fim = quebra
        fatia = texto[inicio:fim].strip()
        if fatia:
            fatias.append(fatia)
        if fim >= n:
            break
        proximo = fim - overlap
        if proximo <= inicio:
            proximo = fim
        inicio = proximo
        while inicio < n and texto[inicio].isspace():
            inicio += 1
    return fatias
