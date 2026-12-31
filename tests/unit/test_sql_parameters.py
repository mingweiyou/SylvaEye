"""Keep query text constant and bind user values separately."""
import ast
import sqlite3
from pathlib import Path
from unittest.mock import Mock

import pytest

from app.db.repository import console_overview_records


def test_database_calls_use_static_sql():
    for base in ("app", "scripts", "tests"):
        for file in Path(base).rglob("*.py"):
            tree = ast.parse(file.read_text(encoding="utf-8-sig"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or not node.args:
                    continue
                method = getattr(node.func, "attr", "")
                if method not in {"execute", "executemany", "executescript"}:
                    continue
                sql = node.args[0]
                if method == "executescript" and isinstance(sql, ast.Name) and sql.id == "SCHEMA_SQL":
                    assert any(isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant)
                               and any(getattr(t,"id","")=="SCHEMA_SQL" for t in n.targets) for n in tree.body)
                    continue
                assert isinstance(sql, ast.Constant) and isinstance(sql.value, str), (file, node.lineno)


@pytest.mark.parametrize("snapshot", [None, "山脊 A", "O'Brien", "v_2%"])
def test_console_overview_binds_sector_and_snapshot(snapshot):
    db = Mock(spec=sqlite3.Connection)
    sector = "O'Brien 的样区"
    console_overview_records(db, sector, snapshot)
    assert db.execute.call_count == 2
    for call in db.execute.call_args_list:
        query, values = call.args
        assert sector not in query and query.count("?") == 3
        assert values == (sector, snapshot, snapshot)
