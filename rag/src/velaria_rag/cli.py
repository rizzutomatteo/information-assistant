import argparse
import json
import logging
from pathlib import Path

from .config import Settings


def main():
    parser = argparse.ArgumentParser(description="Knowledge base pubblica di Velaria")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("prepara", "indicizza"):
        command = commands.add_parser(name)
        selection = command.add_mutually_exclusive_group()
        selection.add_argument("--solo-faq", action="store_true")
        selection.add_argument("--fonte", action="append", help="Percorso relativo di un documento")
        selection.add_argument(
            "--documenti", type=int, help="Campione: primi N documenti e tutte le FAQ"
        )
    commands.add_parser("modelli")
    commands.add_parser("stato")
    serve = commands.add_parser("server")
    serve.add_argument("--host", default="0.0.0.0")
    serve.add_argument("--port", default=8001, type=int)
    search = commands.add_parser("cerca")
    search.add_argument("question")
    search.add_argument("--mode", choices=["hybrid", "vector", "text"], default="hybrid")
    search.add_argument("--product")
    search.add_argument("--edition")
    evaluate = commands.add_parser("valuta")
    evaluate.add_argument("file", type=Path)
    golden = commands.add_parser("valuta-golden", help="Benchmark del solo retrieval")
    golden.add_argument("file", type=Path)
    golden.add_argument("--split", choices=["sviluppo", "test"], default="sviluppo")
    golden.add_argument("--filters", choices=["none", "oracle"], default="none")
    golden.add_argument("--verified-only", action="store_true")
    golden.add_argument("--limit", type=int, help="Prova parziale, marcata come tale nel report")
    replay = commands.add_parser("rivaluta-golden", help="Ricalcola metriche su hit già salvati")
    replay.add_argument("directory", type=Path)
    replay.add_argument("file", type=Path, help="Lo stesso golden della prova originale")
    ranking = commands.add_parser(
        "confronta-ranking", help="Confronto sullo stesso pool di candidati"
    )
    ranking.add_argument("file", type=Path)
    ranking.add_argument("--candidates", nargs="+", type=int, default=[40, 80])
    ranking.add_argument("--weights", nargs="+", type=float, default=[0, 0.25, 0.5, 1])
    ranking.add_argument("--split", choices=["sviluppo", "test"], default="sviluppo")
    ranking.add_argument("--limit", type=int)
    ragas = commands.add_parser("valuta-ragas", help="Giudica solo i contesti già recuperati")
    ragas.add_argument("directory", type=Path, help="Cartella di un benchmark completo")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    settings = Settings.from_env()
    if args.command == "server":
        import uvicorn

        from .api import create_app

        uvicorn.run(create_app(settings), host=args.host, port=args.port)
    elif args.command in {"prepara", "indicizza"}:
        from .ingest import index, prepare

        if args.documenti is not None and args.documenti < 1:
            parser.error("--documenti deve essere positivo")
        bundle = prepare(
            settings,
            faqs_only=args.solo_faq,
            document_limit=args.documenti,
            source_paths=args.fonte,
        )
        result = index(settings, bundle) if args.command == "indicizza" else bundle[0]["counts"]
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.command == "modelli":
        from .embedding import Embeddings

        client = Embeddings(settings)
        try:
            client.pull()
            print(client.identity())
        finally:
            client.close()
    elif args.command == "stato":
        from .database import Database

        status = Database(settings.database).export_status()
        status.pop("sources", None)
        print(json.dumps(status, ensure_ascii=False, indent=2))
    elif args.command == "cerca":
        from .retrieval import Filters, Retriever

        retriever = Retriever(settings)
        try:
            print(
                json.dumps(
                    retriever.search(
                        args.question,
                        Filters(
                            product=args.product,
                            edition=args.edition,
                        ),
                        mode=args.mode,
                    ),
                    ensure_ascii=False,
                    indent=2,
                )
            )
        finally:
            retriever.close()
    elif args.command == "valuta":
        from .evaluate import evaluate

        print(json.dumps(evaluate(settings, args.file), ensure_ascii=False, indent=2))
    elif args.command == "valuta-golden":
        from .golden import benchmark

        result = benchmark(
            settings,
            args.file,
            split=args.split,
            filters=args.filters,
            verified_only=args.verified_only,
            limit=args.limit,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.command == "rivaluta-golden":
        from .golden import rescore

        print(
            json.dumps(rescore(settings, args.directory, args.file), ensure_ascii=False, indent=2)
        )
    elif args.command == "confronta-ranking":
        from .ranking import compare_ranking

        results = [
            compare_ranking(
                settings,
                args.file,
                candidates=n,
                weights=args.weights,
                split=args.split,
                limit=args.limit,
            )
            for n in args.candidates
        ]
        print(json.dumps(results, ensure_ascii=False, indent=2))
    elif args.command == "valuta-ragas":
        from .ragas_eval import evaluate_contexts

        print(json.dumps(evaluate_contexts(args.directory), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
