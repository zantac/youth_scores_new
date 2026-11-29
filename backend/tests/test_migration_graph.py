"""The migration files form a graph the deploy can walk: unique ids, no missing
parents, no extra heads. Each of these has crashed a Railway deploy before."""

from collections import Counter
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


def _ids():
    """(revision, parents) of every file, read without alembic so duplicates show."""
    import ast

    for path in (MIGRATIONS / "versions").glob("*.py"):
        values = {}
        for node in ast.parse(path.read_text(encoding="utf-8-sig")).body:
            targets = (node.targets if isinstance(node, ast.Assign)
                       else [node.target] if isinstance(node, ast.AnnAssign) else [])
            for t in targets:
                if isinstance(t, ast.Name) and t.id in ("revision", "down_revision"):
                    values[t.id] = ast.literal_eval(node.value)
        parents = values.get("down_revision")
        yield values["revision"], (parents,) if isinstance(parents, str) else (parents or ())


def test_revision_ids_are_unique():
    counts = Counter(rev for rev, _ in _ids())
    assert [r for r, n in counts.items() if n > 1] == []


def test_every_parent_exists():
    graph = list(_ids())
    known = {rev for rev, _ in graph}
    assert {p for _, parents in graph for p in parents} - known == set()


def test_no_new_heads():
    # Two heads are a known leftover of the 2026-11-18 fork (deploys use
    # `flask db upgrade heads`). A third means a migration forked by accident.
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS))
    assert len(ScriptDirectory.from_config(config).get_heads()) <= 2
