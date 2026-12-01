"""Embeddings da base de conhecimento via OpenAI."""

from openai import DefaultHttpxClient, OpenAI

from app.config import get_settings

_LOTE = 100


def embed(textos: list[str]) -> list[list[float]]:
    if not textos:
        return []
    s = get_settings()
    if not s.openai_api_key:
        raise RuntimeError("OPENAI_API_KEY não configurada")

    cliente = OpenAI(
        api_key=s.openai_api_key,
        timeout=s.openai_timeout_s,
        http_client=DefaultHttpxClient(proxy=s.openai_proxy) if s.openai_proxy else None,
    )
    vetores: list[list[float]] = []
    with cliente:
        for inicio in range(0, len(textos), _LOTE):
            lote = textos[inicio : inicio + _LOTE]
            resposta = cliente.embeddings.create(model=s.kb_embedding_model, input=lote)
            if len(resposta.data) != len(lote):
                raise RuntimeError("A OpenAI retornou um número inesperado de embeddings")
            ordenados = sorted(resposta.data, key=lambda item: item.index)
            vetores.extend(item.embedding for item in ordenados)
    return vetores
