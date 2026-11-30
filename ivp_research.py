"""Curated IVP framework and dated research evidence."""
import json
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PATH = ROOT / "data" / "ivp-research.json"
EXAMPLE = ROOT / "examples" / "ivp-research.json"


@lru_cache(maxsize=1)
def read_research(path, _modified):
    return json.loads(path.read_text(encoding="utf-8"))


def context(code, valuation):
    path = PATH if PATH.is_file() else EXAMPLE
    research = read_research(path, path.stat().st_mtime_ns)
    sector = valuation.get("sector")
    industry = next((item for item in research["industries"] if item["sector"] == sector), None)
    return {
        "code": code,
        "valuation": valuation,
        "framework": research["framework"],
        "industries": research["industries"],
        "industry": industry,
        "team": research["team"].get(code),
    }
