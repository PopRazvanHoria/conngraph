import json
from pathlib import Path

import pytest

from conngraph import GraphStore, Registry

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = ROOT / "schema"
SAMPLE = ROOT / "data" / "sample" / "fictional.json"


@pytest.fixture
def registry() -> Registry:
    return Registry.load(SCHEMA_DIR)


@pytest.fixture
def sample_data() -> dict:
    return json.loads(SAMPLE.read_text(encoding="utf-8"))


@pytest.fixture
def store(registry, sample_data):
    with GraphStore(":memory:", registry) as s:
        s.import_data(sample_data)
        yield s
