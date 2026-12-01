"""CLI da base de conhecimento.

    python -m kb schema
    python -m kb trello --limite 5
    python -m kb docs
    python -m kb tudo
    python -m kb buscar "renovação de licença"
"""

import argparse

from kb.db import criar_schema


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m kb")
    sub = parser.add_subparsers(dest="comando", required=True)
    sub.add_parser("schema", help="cria a extensão vector e a tabela kb_chunks")
    p_trello = sub.add_parser("trello", help="indexa os quadros do Trello")
    p_trello.add_argument("--limite", type=int, metavar="N", help="processa no máximo N cards")
    sub.add_parser("docs", help="indexa os arquivos de KB_DOCS_DIR")
    sub.add_parser("tudo", help="indexa o Trello e os documentos")
    p_buscar = sub.add_parser("buscar", help="busca híbrida na base")
    p_buscar.add_argument("consulta", help="texto da consulta")
    args = parser.parse_args(argv)
    if args.comando == "schema":
        criar_schema()
        print("Schema kb_chunks criado.")
    elif args.comando == "trello":
        from kb.trello import indexar

        indexar(args.limite)
    elif args.comando == "docs":
        from kb.documentos import indexar

        indexar()
    elif args.comando == "tudo":
        from kb.documentos import indexar as indexar_docs
        from kb.trello import indexar as indexar_trello

        indexar_trello()
        indexar_docs()
    elif args.comando == "buscar":
        from app.config import get_settings
        from kb.busca import buscar

        for item in buscar(args.consulta, get_settings().kb_top_k):
            print(f"{item['score']:.4f}  {item['titulo']}")


if __name__ == "__main__":
    main()
