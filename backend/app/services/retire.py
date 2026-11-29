"""板卡退役收口。

一以贯之的规矩：退役必须与在途漏喂、开窗一起收口。两种规矩二选一，由
``settings.retire_policy`` 决定，问的从来不是人：

``reject``（硬拒，默认）
    板上只要还有 ``待补`` 漏喂或 ``开窗``，整笔退役失败：板仍在册，
    退役缺口桶记一条 ``拒退``，``board_in_register=1``。不抹任何在途账。

``force``（强制收口）
    允许拿掉板，但强制收口必须可核：
      * 每条 ``待补`` 漏喂改成 ``强制收口``，并在 ``retire_closure_traces``
        留痕——绝不装成自然 ``已补``，漏喂流水里也看不到 ``已补``；
      * 每个 ``开窗`` 改成 ``强制关窗``，同样留痕；
      * 板行软撤（``retired_at`` 落值），读侧在册投影随之消失；
      * 全部成功后记 ``撤成``。
    任何一步失败则整笔回滚：板仍在册、待补仍是 ``待补``、开窗仍是
    ``开窗``、不落 ``撤成`` 缺口桶；若撤册已被半截落盘则回册。

两条规矩共用同一把 ``BEGIN IMMEDIATE`` 抢锁：退役与开喂狗互斥，读侧看到
的永远是「板在册且债务在途」或「板已撤且债务已核销」之一，不存在幽灵板。
"""
from __future__ import annotations
import sqlite3
from fastapi import HTTPException
from app.db import db
from app.services.common import emit, get_setting, now_iso

POLICY_KEY = "retire_policy"
POLICY_REJECT = "reject"
POLICY_FORCE = "force"

MISS_OPEN = "待补"
MISS_FORCED = "强制收口"
MISS_NATURAL = "已补"
WINDOW_OPEN = "开窗"
WINDOW_CLOSED = "关窗"
WINDOW_FORCED = "强制关窗"

GAP_REJECTED = "拒退"
GAP_RETIRED = "撤成"
GAP_ROLLED_BACK = "回册"


def retire_policy(conn) -> str:
    policy = get_setting(conn, POLICY_KEY, POLICY_REJECT)
    return policy if policy in (POLICY_REJECT, POLICY_FORCE) else POLICY_REJECT


def _debt(conn, board_id: int) -> tuple[list[dict], list[dict]]:
    open_miss = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM miss_ledgers WHERE board_id=? AND status=? ORDER BY id",
            (board_id, MISS_OPEN),
        ).fetchall()
    ]
    open_win = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM reset_windows WHERE board_id=? AND status=? ORDER BY id",
            (board_id, WINDOW_OPEN),
        ).fetchall()
    ]
    return open_miss, open_win


def _gap(
    conn,
    board: sqlite3.Row,
    policy: str,
    outcome: str,
    open_miss: list[dict],
    open_win: list[dict],
    board_in_register: bool,
    detail: str,
) -> int:
    cur = conn.execute(
        """INSERT INTO retirement_gaps(
             board_id, board_name, policy, outcome, open_miss_count,
             open_window_count, board_in_register, detail, at)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (
            board["id"],
            board["name"],
            policy,
            outcome,
            len(open_miss),
            len(open_win),
            1 if board_in_register else 0,
            detail,
            now_iso(),
        ),
    )
    return int(cur.lastrowid)


def _trace(
    conn,
    retirement_id: int,
    board_id: int,
    target_kind: str,
    target_id: int,
    from_status: str,
    to_status: str,
    reason: str,
) -> None:
    conn.execute(
        """INSERT INTO retire_closure_traces(
             retirement_id, board_id, target_kind, target_id,
             from_status, to_status, reason, at)
           VALUES (?,?,?,?,?,?,?,?)""",
        (retirement_id, board_id, target_kind, target_id,
         from_status, to_status, reason, now_iso()),
    )


def _refuse(conn, board: sqlite3.Row, policy: str, open_miss, open_win, reason: str) -> None:
    _gap(
        conn, board, policy, GAP_REJECTED, open_miss, open_win, True,
        f"在途未清，拒退：待补漏喂{len(open_miss)}条、开窗{len(open_win)}个；{reason}",
    )
    emit(conn, "退役拒退", f"板#{board['id']} {board['name']} 在途未清：{reason}", str(board["id"]))
    conn.commit()
    raise HTTPException(
        409,
        {
            "结论": "拒退",
            "规矩": policy,
            "板仍在册": True,
            "待补漏喂": len(open_miss),
            "开窗": len(open_win),
            "原因": reason,
        },
    )


def retire_board(board_id: int) -> dict:
    with db(immediate=True) as conn:
        board = conn.execute("SELECT * FROM boards WHERE id=?", (board_id,)).fetchone()
        if not board:
            raise HTTPException(404, "板不存在")
        policy = retire_policy(conn)
        open_miss, open_win = _debt(conn, board_id)

        if board["retired_at"] is not None:
            # 已撤的板再点退役：读侧回放，不重复收口、不再开缺口桶。
            _gap(
                conn, board, policy, GAP_RETIRED, open_miss, open_win, False,
                f"重复点退役：已于 {board['retired_at']} 撤册（{board['retire_mode']}），无重复收口",
            )
            emit(conn, "退役重放", f"板#{board_id} {board['name']} 已撤，重放无副作用", str(board_id))
            conn.commit()
            return {
                "ok": True,
                "结论": "已撤（重放）",
                "规矩": board["retire_mode"],
                "板仍在册": False,
                "id": board_id,
            }

        if policy == POLICY_REJECT:
            if open_miss or open_win:
                _refuse(
                    conn, board, policy, open_miss, open_win,
                    f"规矩=>{POLICY_REJECT}：在途未清则整笔失败",
                )

        retirement_id = _gap(
            conn, board, policy, "收口中", open_miss, open_win, True,
            "开始收口",
        )

        try:
            if policy == POLICY_FORCE:
                for m in open_miss:
                    before = conn.total_changes
                    conn.execute(
                        "UPDATE miss_ledgers SET status=?, closed_at=?, detail=? WHERE id=? AND status=?",
                        (
                            MISS_FORCED,
                            now_iso(),
                            f"{m['detail']} | 退役强制收口#{retirement_id}（非自然已补）",
                            m["id"],
                            MISS_OPEN,
                        ),
                    )
                    if conn.total_changes == before:
                        raise RuntimeError(f"漏喂台账#{m['id']} 强制收口未生效")
                    _trace(conn, retirement_id, board_id, "漏喂台账", m["id"], MISS_OPEN, MISS_FORCED,
                           f"退役强制收口#{retirement_id}：不是自然已补")
                for w in open_win:
                    before = conn.total_changes
                    conn.execute(
                        "UPDATE reset_windows SET status=?, closes_at=? WHERE id=? AND status=?",
                        (WINDOW_FORCED, now_iso(), w["id"], WINDOW_OPEN),
                    )
                    if conn.total_changes == before:
                        raise RuntimeError(f"复位窗#{w['id']} 强制关窗未生效")
                    _trace(conn, retirement_id, board_id, "复位窗", w["id"], WINDOW_OPEN, WINDOW_FORCED,
                           f"退役强制关窗#{retirement_id}")

            # 收口后复核：在途债务必须归零，否则不许撤板。
            left_miss, left_win = _debt(conn, board_id)
            if left_miss or left_win:
                raise RuntimeError(
                    f"收口复核失败：待补{len(left_miss)}、开窗{len(left_win)}"
                )

            retired_at = now_iso()
            before = conn.total_changes
            conn.execute(
                "UPDATE boards SET retired_at=?, retire_mode=?, retire_ref=? WHERE id=? AND retired_at IS NULL",
                (retired_at, policy, retirement_id, board_id),
            )
            if conn.total_changes == before:
                raise RuntimeError("板软撤未生效")

            conn.execute(
                "UPDATE retirement_gaps SET outcome=?, board_in_register=0, detail=? WHERE id=?",
                (GAP_RETIRED, f"收口完成，板已撤；强制收口痕 {len(open_miss)}漏喂/{len(open_win)}窗", retirement_id),
            )
            emit(conn, "板卡撤册", f"板#{board_id} {board['name']} 已撤（{policy}）", str(board_id))
            conn.commit()
        except Exception as exc:
            # 半截撤册必须整笔回：板回册、债务回原状、不记撤成。
            conn.rollback()
            _rollback_after_failure(board_id, retirement_id, policy, exc)
            raise HTTPException(500, {"结论": "强收失败须回册", "原因": str(exc)}) from exc

        return {
            "ok": True,
            "结论": "撤成",
            "规矩": policy,
            "板仍在册": False,
            "id": board_id,
            "退役缺口桶": retirement_id,
            "强制收口": {
                "待补漏喂": len(open_miss),
                "开窗": len(open_win),
            },
        }


def _rollback_after_failure(
    board_id: int, retirement_id: int, policy: str, exc: Exception
) -> None:
    """清掉半截痕迹并回册，再用一条独立事务记账。"""
    with db(immediate=True) as conn:
        board = conn.execute("SELECT * FROM boards WHERE id=?", (board_id,)).fetchone()
        if not board:
            return
        conn.execute(
            "DELETE FROM retire_closure_traces WHERE retirement_id=?", (retirement_id,)
        )
        # 把任何被半截改走的债务拉回原状（防御性；正常回滚已复原）。
        conn.execute(
            "UPDATE miss_ledgers SET status=?, closed_at=NULL WHERE board_id=? AND status=?",
            (MISS_OPEN, board_id, MISS_FORCED),
        )
        conn.execute(
            "UPDATE reset_windows SET status=? WHERE board_id=? AND status=?",
            (WINDOW_OPEN, board_id, WINDOW_FORCED),
        )
        conn.execute(
            "UPDATE boards SET retired_at=NULL, retire_mode=NULL, retire_ref=NULL WHERE id=?",
            (board_id,),
        )
        conn.execute("UPDATE retirement_gaps SET outcome=? WHERE id=?", ("收口失败", retirement_id))
        _gap(
            conn, board, policy, GAP_ROLLED_BACK, [], [], True,
            f"强制收口失败，板已回册：{exc}",
        )
        emit(conn, "退役回册", f"板#{board_id} {board['name']} 强收失败已回册", str(board_id))
        conn.commit()
