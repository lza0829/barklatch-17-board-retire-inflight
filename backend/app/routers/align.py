from __future__ import annotations
from fastapi import APIRouter
from app.db import db
from app.services.common import row_to_dict, rows_to_list

router = APIRouter(tags=["对读屏"])


def _board_view(conn) -> list[dict]:
    """在册投影：只回未撤的板。撤册后此处必须跟掉。"""
    return rows_to_list(
        conn.execute("SELECT * FROM boards WHERE retired_at IS NULL ORDER BY id").fetchall()
    )


@router.get("/对读")
def align_snapshot():
    with db() as conn:
        boards = _board_view(conn)
        retired = rows_to_list(
            conn.execute(
                "SELECT * FROM boards WHERE retired_at IS NOT NULL ORDER BY id"
            ).fetchall()
        )
        open_windows = rows_to_list(
            conn.execute("SELECT * FROM reset_windows WHERE status='开窗' ORDER BY id").fetchall()
        )
        open_miss = rows_to_list(
            conn.execute("SELECT * FROM miss_ledgers WHERE status='待补' ORDER BY id").fetchall()
        )
        recent_feeds = rows_to_list(
            conn.execute("SELECT * FROM feed_ticks ORDER BY id DESC LIMIT 12").fetchall()
        )
        recent_writes = rows_to_list(
            conn.execute("SELECT * FROM write_attempts ORDER BY id DESC LIMIT 12").fetchall()
        )
        recent_gaps = rows_to_list(
            conn.execute("SELECT * FROM retirement_gaps ORDER BY id DESC LIMIT 12").fetchall()
        )
        recent_traces = rows_to_list(
            conn.execute("SELECT * FROM retire_closure_traces ORDER BY id DESC LIMIT 12").fetchall()
        )
        return {
            "板卡投影": boards,
            "退役投影": retired,
            "开窗投影": open_windows,
            "待补漏喂": open_miss,
            "近节拍": recent_feeds,
            "近写口": recent_writes,
            "退役缺口桶": recent_gaps,
            "强制收口痕": recent_traces,
        }


@router.get("/对读/板/{board_id}")
def align_board(board_id: int):
    with db() as conn:
        board = row_to_dict(conn.execute("SELECT * FROM boards WHERE id=?", (board_id,)).fetchone())
        win = row_to_dict(
            conn.execute(
                "SELECT * FROM reset_windows WHERE board_id=? ORDER BY id DESC LIMIT 1",
                (board_id,),
            ).fetchone()
        )
        miss = row_to_dict(
            conn.execute(
                "SELECT * FROM miss_ledgers WHERE board_id=? ORDER BY id DESC LIMIT 1",
                (board_id,),
            ).fetchone()
        )
        last_feed = row_to_dict(
            conn.execute(
                "SELECT * FROM feed_ticks WHERE board_id=? ORDER BY id DESC LIMIT 1",
                (board_id,),
            ).fetchone()
        )
        gap = row_to_dict(
            conn.execute(
                "SELECT * FROM retirement_gaps WHERE board_id=? ORDER BY id DESC LIMIT 1",
                (board_id,),
            ).fetchone()
        )
        traces = rows_to_list(
            conn.execute(
                "SELECT * FROM retire_closure_traces WHERE board_id=? ORDER BY id",
                (board_id,),
            ).fetchall()
        )
        return {
            "板": board,
            "在册": bool(board) and board.get("retired_at") is None,
            "最近复位窗": win,
            "最近漏喂": miss,
            "最近节拍": last_feed,
            "最近退役缺口": gap,
            "强制收口痕": traces,
        }
