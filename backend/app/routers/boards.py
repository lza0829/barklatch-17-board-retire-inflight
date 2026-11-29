from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from app.db import db
from app.services.common import emit, now_iso, row_to_dict, rows_to_list
from app.services.retire import retire_board as settle_retirement

router = APIRouter(tags=["板卡册"])


class BoardIn(BaseModel):
    name: str = Field(min_length=1)
    timeout_sec: int = Field(default=8, ge=1, le=120)
    note: str = ""


@router.get("/板卡")
def list_boards(include_retired: bool = False):
    """在册列表。默认只回未撤的板；撤册后的板不再进在册投影。"""
    with db() as conn:
        if include_retired:
            rows = conn.execute("SELECT * FROM boards ORDER BY id").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM boards WHERE retired_at IS NULL ORDER BY id"
            ).fetchall()
        return rows_to_list(rows)


@router.post("/板卡")
def create_board(body: BoardIn):
    with db(immediate=True) as conn:
        cur = conn.execute(
            "INSERT INTO boards(name, timeout_sec, latch_state, feed_generation, last_feed_at, note) VALUES (?,?,?,?,?,?)",
            (body.name, body.timeout_sec, "开闩", 1, now_iso(), body.note),
        )
        bid = cur.lastrowid
        emit(conn, "板卡登记", f"板#{bid} {body.name}", str(bid))
        return row_to_dict(conn.execute("SELECT * FROM boards WHERE id=?", (bid,)).fetchone())


@router.post("/板卡/{board_id}/撤册")
def retire_board(board_id: int):
    return settle_retirement(board_id)


@router.get("/退役缺口")
def list_retirement_gaps(board_id: int | None = None):
    with db() as conn:
        if board_id is None:
            rows = conn.execute(
                "SELECT * FROM retirement_gaps ORDER BY id DESC LIMIT 200"
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM retirement_gaps WHERE board_id=? ORDER BY id DESC",
                (board_id,),
            ).fetchall()
        return rows_to_list(rows)


@router.get("/退役收口痕")
def list_closure_traces(board_id: int | None = None):
    with db() as conn:
        if board_id is None:
            rows = conn.execute(
                "SELECT * FROM retire_closure_traces ORDER BY id DESC LIMIT 200"
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM retire_closure_traces WHERE board_id=? ORDER BY id DESC",
                (board_id,),
            ).fetchall()
        return rows_to_list(rows)
