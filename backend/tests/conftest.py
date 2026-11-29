import os
import sys
from pathlib import Path

# Point the app at a throwaway DB before any app module imports config.
_TMP = Path(__file__).resolve().parent / "_tmp"
_TMP.mkdir(exist_ok=True)
os.environ["BARKLATCH_DB"] = str(_TMP / "test.db")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

from app import config  # noqa: E402

config.DB_PATH = Path(os.environ["BARKLATCH_DB"])


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient
    from app.main import app
    from app.db import db
    from app.seed import seed_if_empty

    with db() as conn:
        for table in (
            "retire_closure_traces",
            "retirement_gaps",
            "write_attempts",
            "miss_ledgers",
            "reset_windows",
            "latch_events",
            "feed_ticks",
            "events",
            "settings",
            "boards",
        ):
            conn.execute(f"DELETE FROM {table}")
    seed_if_empty()
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def set_policy(client):
    def _set(policy: str):
        r = client.post("/api/板规", json={"key": "retire_policy", "value": policy})
        assert r.status_code == 200

    return _set


def make_debt(client, board_id: int = 1):
    """扳闩一块板：同时产生 待补 漏喂 + 开窗。"""
    r = client.post("/api/闩/扳闩", json={"board_id": board_id, "reason": "超时未喂"})
    assert r.status_code == 200, r.text
    return r.json()
