"""Modelos de texto: corpo HTML do ofício e texto do despacho (anotação do marcador)."""
import re
from html import escape, unescape

from .militares import Militar

_TAG_HTML = re.compile(r"<[^>]+>")
_SPLIT_P = re.compile(r"</p\s*>", re.I)
_OPEN_P = re.compile(r"<p[^>]*>", re.I)


_DESCARTAR = re.compile(
    r"^(?:"
    r"governo do estado de minas gerais|"
    r"corpo de bombeiros militar de minas gerais|"
    r"embm\d*|"
    r"of[ií]cio\s+cbmmg\b.*|"
    r"belo horizonte,\s+\d{1,2}\s+de\s+\w+\s+de\s+\d{4}\.?|"
    r"atenciosamente[,.]?|"
    r"respeitosamente[,.]?"
    r")$",
    re.IGNORECASE,
)


def _texto_paragrafo(paragrafo: str) -> str:
    """Remove tags e linhas de timbre, fecho ou assinatura que a IA às vezes devolve."""
    texto = unescape((paragrafo or "").strip())
    texto = _TAG_HTML.sub("", texto)
    linhas = []
    for ln in re.split(r"[\r\n]+", texto):
        ln = " ".join(ln.split()).strip(" ,;")
        if ln and not _DESCARTAR.match(ln):
            linhas.append(ln)
    return " ".join(linhas)


def _normalizar_paragrafos(paragrafos: list[str]) -> list[str]:
    """Separa blocos '<p>..</p>, <p>..</p>' e remove tags residualmente."""
    saida: list[str] = []
    for bruto in paragrafos:
        if not bruto or not str(bruto).strip():
            continue
        partes = _SPLIT_P.split(str(bruto)) if _SPLIT_P.search(str(bruto)) else [str(bruto)]
        for parte in partes:
            texto = _texto_paragrafo(_OPEN_P.sub("", parte).strip(" ,;"))
            if texto:
                saida.append(texto)
    return saida


def oficio_html(
    assunto: str,
    referencia: str,
    destinatario: str,
    paragrafos: list[str],
    signatario: Militar,
) -> str:
    """Só os parágrafos da IA. Cabeçalho, vocativo, 'Atenciosamente' e assinatura ficam no modelo do SEI."""
    del assunto, referencia, destinatario, signatario
    return "".join(
        f'<p class="Texto_Justificado_Recuo_Primeira_Linha">{escape(p)}</p>'
        for p in _normalizar_paragrafos(paragrafos)
    )

def corpo_oficio(
    assunto: str,
    referencia: str,
    destinatarios: list[str],
    paragrafos: list[str],
    nome: str,
    graduacao: str,
    funcao: str,
) -> str:
    """
    Corpo do ofício no formato do criador Selenium (cria_oficio):
    assunto, referência, vocativo, parágrafos, fecho e assinatura.
    O conteúdo entra no /html/body do editor, sem reaproveitar o HTML do modelo do SEI.
    """
    nome = (nome or "").strip().upper()
    graduacao = (graduacao or "").strip().upper()
    funcao = (funcao or "").strip().upper()
    dests = [d.strip().rstrip(",") for d in destinatarios if d and d.strip()]
    blocos = [
        f'<p class="Texto_Alinhado_Esquerda"><strong>Assunto: {escape(assunto.strip())}</strong></p>',
        f'<p class="Texto_Alinhado_Esquerda"><strong>Referencia: {escape(referencia.strip())}</strong></p>',
        '<p class="Texto_Justificado_Recuo_Primeira_Linha">&nbsp;</p>',
    ]
    for dest in dests:
        blocos.append(
            f'<p class="Texto_Justificado_Recuo_Primeira_Linha"><strong>{escape(dest)},</strong></p>'
        )
    blocos.append('<p class="Texto_Justificado_Recuo_Primeira_Linha">&nbsp;</p>')
    blocos.extend(
        f'<p class="Texto_Justificado_Recuo_Primeira_Linha">{escape(p)}</p>'
        for p in _normalizar_paragrafos(paragrafos)
    )
    blocos.extend(
        [
            '<p class="Texto_Justificado_Recuo_Primeira_Linha">&nbsp;</p>',
            '<p class="Texto_Justificado_Recuo_Primeira_Linha">Respeitosamente,</p>',
            '<p style="margin-top:0; margin-right:0; margin-bottom:11px; margin-left:0">&nbsp;</p>',
            f'<p class="Nome_Signatário">{escape(nome)}, {escape(graduacao)}</p>',
            f'<p class="Nome_Signatário">{escape(funcao)}</p>',
        ]
    )
    return "\n".join(blocos)


def paragrafos_html(paragrafos: list[str]) -> str:
    """Corpo em <p> simples (Despacho / Parecer Técnico: o SEI já traz o modelo)."""
    return "".join(f"<p>{escape(p)}</p>" for p in _normalizar_paragrafos(paragrafos))


def juntar_itens(itens: list[str]) -> str:
    if len(itens) <= 1:
        return "".join(itens)
    return ", ".join(itens[:-1]) + " e " + itens[-1]


def despacho(
    destinatario: Militar,
    documentos: list[str],
    assunto: str,
    complemento: str,
    assinatura: str,
) -> str:
    """
    Ex.: "Sr. Maj Rocha. Encaminho a V.Sa. para análise e despacho o Ofício 585 (151163165),
          que trata de <assunto>. <complemento>. Resp, Cap Cleyton."
    """
    inicio = f"{destinatario.tratamento} {destinatario.nome_guerra}".strip()
    verbo = "trata" if len(documentos) == 1 else "tratam"
    complemento = complemento.strip().rstrip(".")
    assunto = assunto.strip().rstrip(".")
    # "Resposta sobre..." -> "resposta sobre..."; siglas ("BIR ...") ficam como estão
    if assunto[:2].istitle():
        assunto = assunto[0].lower() + assunto[1:]
    texto = (
        f"{inicio}. {destinatario.encaminhamento} {juntar_itens(documentos)}, "
        f"que {verbo} de {assunto}. "
    )
    if complemento:
        texto += f"{complemento}. "
    return texto + f"{destinatario.despedida} {assinatura}."
