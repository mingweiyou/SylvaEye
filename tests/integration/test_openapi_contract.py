import json
from pathlib import Path

from app.main import app


def test_openapi_file_matches_runtime_contract() -> None:
    contract = json.loads(Path("spec/openapi.yaml").read_text(encoding="utf-8"))
    runtime = app.openapi()
    assert contract["paths"] == runtime["paths"]
    for path, operations in runtime["paths"].items():
        assert set(contract["paths"][path]) == set(operations)
    assert set(contract["components"]["schemas"]) == set(runtime["components"]["schemas"])
    assert contract["components"]["schemas"] == runtime["components"]["schemas"]
    assert len(runtime["paths"]) >= 10
