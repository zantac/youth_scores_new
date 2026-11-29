"""Fail when a model's table or column is missing from the migrated database.

Run after `flask db upgrade heads` (CI does, on MySQL). It catches a model change
shipped without its migration, which the test suite can't see: the tests build
their database from the models, not from the migrations.

    cd backend && PYTHONPATH=. python scripts/check_schema.py
"""
import sys

import sqlalchemy as sa

from app import create_app
from app.extensions import db


def missing() -> list[str]:
    insp = sa.inspect(db.engine)
    tables = set(insp.get_table_names())
    out = []
    for table in db.metadata.sorted_tables:
        if table.name not in tables:
            out.append(f"table {table.name}")
            continue
        have = {c["name"] for c in insp.get_columns(table.name)}
        out += [f"column {table.name}.{c.name}" for c in table.columns if c.name not in have]
    return out


if __name__ == "__main__":
    with create_app().app_context():
        problems = missing()
    for p in problems:
        print(f"MISSING {p}")
    print("schema OK" if not problems else f"{len(problems)} missing — add a migration")
    sys.exit(1 if problems else 0)
