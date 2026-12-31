from __future__ import annotations

import argparse

from prometheus_observatory.database import SessionLocal
from prometheus_observatory.models import Corpus
from prometheus_observatory.snapshot_reactors import backfill_reactors


def backfill(corpus_id: str) -> str:
    with SessionLocal() as session:
        if session.get(Corpus, corpus_id) is None:
            raise SystemExit("Архив не найден.")
        result = backfill_reactors(session, corpus_id)
    if result.messages_with_names == 0:
        return "В этом архиве имён нет, нужен новый экспорт."
    return (
        f"Сообщений с именами: {result.messages_with_names}. "
        f"Добавлено записей: {result.rows}."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Fill the names of people who reacted from the raw messages of an archive"
    )
    parser.add_argument("corpus_id")
    print(backfill(parser.parse_args().corpus_id))
