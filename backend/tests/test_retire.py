import threading
from unittest import mock


def _registry_ids(client):
    return {b["id"] for b in client.get("/api/板卡").json()}


def _open_miss(client, board_id):
    return [m for m in client.get(f"/api/漏喂?board_id={board_id}").json() if m["status"] == "待补"]


def _open_windows(client, board_id):
    return [w for w in client.get(f"/api/复位窗?board_id={board_id}").json() if w["status"] == "开窗"]


def _gaps(client, board_id):
    return client.get(f"/api/退役缺口?board_id={board_id}").json()


def _traces(client, board_id):
    return client.get(f"/api/退役收口痕?board_id={board_id}").json()


def _align_board(client, board_id):
    return client.get(f"/api/对读/板/{board_id}").json()


# ---------------------------------------------------------------- reject arm


def test_reject_with_open_miss_and_window_fails_whole_and_board_stays(client, set_policy):
    set_policy("reject")
    make = client.post("/api/闩/扳闩", json={"board_id": 1, "reason": "超时未喂"})
    assert make.status_code == 200
    before = _align_board(client, 1)

    r = client.post("/api/板卡/1/撤册")
    assert r.status_code == 409, r.text
    body = r.json()["detail"]
    assert body["结论"] == "拒退"
    assert body["板仍在册"] is True

    # 板仍在册
    assert 1 in _registry_ids(client)
    after = _align_board(client, 1)
    assert after["在册"] is True
    # 在途债务原样保留，不得被抹
    assert after["最近漏喂"]["status"] == "待补"
    assert after["最近复位窗"]["status"] == "开窗"
    assert before["最近漏喂"]["id"] == after["最近漏喂"]["id"]

    # 退役缺口桶记「拒退」，绝不记「撤成」
    gaps = _gaps(client, 1)
    assert [g["outcome"] for g in gaps] == ["拒退"]
    assert gaps[0]["board_in_register"] == 1
    # 无强制收口痕
    assert _traces(client, 1) == []


def test_reject_with_only_open_window_also_refuses(client, set_policy):
    set_policy("reject")
    # miss_auto_open 关掉，只留开窗
    client.post("/api/板规", json={"key": "miss_auto_open", "value": "0"})
    client.post("/api/闩/扳闩", json={"board_id": 2, "reason": "超时未喂"})
    assert _open_miss(client, 2) == []
    assert _open_windows(client, 2) != []
    r = client.post("/api/板卡/2/撤册")
    assert r.status_code == 409
    assert 2 in _registry_ids(client)


def test_reject_after_natural_close_then_retire_allowed(client, set_policy):
    set_policy("reject")
    make = client.post("/api/闩/扳闩", json={"board_id": 1, "reason": "超时未喂"})
    assert make.status_code == 200
    # 关闭漏喂与复位窗（自然收口）
    for m in _open_miss(client, 1):
        assert client.post("/api/漏喂/关闭", json={"ledger_id": m["id"], "note": "已补"}).status_code == 200
    assert client.post("/api/闩/恢复", json={"board_id": 1, "reason": "人工恢复"}).status_code == 200
    assert _open_miss(client, 1) == []
    assert _open_windows(client, 1) == []

    r = client.post("/api/板卡/1/撤册")
    assert r.status_code == 200, r.text
    assert r.json()["结论"] == "撤成"
    assert 1 not in _registry_ids(client)
    # 缺口桶记撤成，且不是强制收口
    gaps = _gaps(client, 1)
    assert gaps[0]["outcome"] == "撤成"
    assert gaps[0]["board_in_register"] == 0
    assert _traces(client, 1) == []
    # 对读在册投影跟掉
    assert all(b["id"] != 1 for b in client.get("/api/对读").json()["板卡投影"])


# ---------------------------------------------------------------- force arm


def test_force_settles_miss_and_window_with_trace_not_natural(client, set_policy):
    set_policy("force")
    client.post("/api/闩/扳闩", json={"board_id": 3, "reason": "超时未喂"})
    miss_ids = [m["id"] for m in _open_miss(client, 3)]
    win_ids = [w["id"] for w in _open_windows(client, 3)]
    assert miss_ids and win_ids

    r = client.post("/api/板卡/3/撤册")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["结论"] == "撤成"
    assert body["强制收口"] == {"待补漏喂": len(miss_ids), "开窗": len(win_ids)}

    # 板已撤，在册列表与对读投影都跟掉
    assert 3 not in _registry_ids(client)
    assert all(b["id"] != 3 for b in client.get("/api/对读").json()["板卡投影"])
    assert _align_board(client, 3)["在册"] is False

    # 漏喂不得装成自然已补：全是「强制收口」
    ledgers = client.get("/api/漏喂?board_id=3").json()
    assert ledgers, "漏喂流水须保留可重放"
    assert all(m["status"] == "强制收口" for m in ledgers)
    assert all(m["status"] != "已补" for m in ledgers)
    # 开窗不得装成自然关窗
    wins = client.get("/api/复位窗?board_id=3").json()
    assert all(w["status"] == "强制关窗" for w in wins)
    assert all(w["status"] != "关窗" for w in wins)

    # 强制收口痕可核：每条债务一条痕，来源即退役缺口桶
    traces = _traces(client, 3)
    assert len(traces) == len(miss_ids) + len(win_ids)
    gap_ids = {g["id"] for g in _gaps(client, 3) if g["outcome"] == "撤成"}
    assert {t["retirement_id"] for t in traces} <= gap_ids
    kinds = sorted(t["target_kind"] for t in traces)
    assert kinds.count("漏喂台账") == len(miss_ids)
    assert kinds.count("复位窗") == len(win_ids)
    assert all(t["to_status"] in ("强制收口", "强制关窗") for t in traces)

    # 对读投影无残留待补/开窗
    snap = client.get("/api/对读").json()
    assert all(m["board_id"] != 3 for m in snap["待补漏喂"])
    assert all(w["board_id"] != 3 for w in snap["开窗投影"])


def test_force_after_debt_naturally_closed_has_no_traces(client, set_policy):
    set_policy("force")
    client.post("/api/闩/扳闩", json={"board_id": 2, "reason": "超时未喂"})
    for m in _open_miss(client, 2):
        client.post("/api/漏喂/关闭", json={"ledger_id": m["id"]})
    client.post("/api/闩/恢复", json={"board_id": 2, "reason": "人工恢复"})
    r = client.post("/api/板卡/2/撤册")
    assert r.status_code == 200
    assert r.json()["结论"] == "撤成"
    assert _traces(client, 2) == []
    assert all(m["status"] == "已补" for m in client.get("/api/漏喂?board_id=2").json())


def test_force_failure_rolls_back_board_into_register(client, set_policy):
    set_policy("force")
    client.post("/api/闩/扳闩", json={"board_id": 1, "reason": "超时未喂"})
    miss_before = [(m["id"], m["status"]) for m in client.get("/api/漏喂?board_id=1").json()]
    win_before = [(w["id"], w["status"]) for w in client.get("/api/复位窗?board_id=1").json()]

    # 打补丁让收口后的复核（第二次 _debt）报出残留债务，制造强制收口失败
    from app.services import retire as retire_mod

    calls = {"n": 0}
    real_debt = retire_mod._debt

    def failing_debt(conn, board_id):
        calls["n"] += 1
        if calls["n"] >= 2:
            return (
                [{"id": 999, "detail": "注入"}],
                [],
            )
        return real_debt(conn, board_id)

    with mock.patch.object(retire_mod, "_debt", side_effect=failing_debt):
        r = client.post("/api/板卡/1/撤册")
    assert r.status_code == 500, r.text

    # 板回册
    assert 1 in _registry_ids(client)
    assert _align_board(client, 1)["在册"] is True
    # 债务回到原状
    assert [(m["id"], m["status"]) for m in client.get("/api/漏喂?board_id=1").json()] == miss_before
    assert [(w["id"], w["status"]) for w in client.get("/api/复位窗?board_id=1").json()] == win_before
    # 无残留强制收口痕
    assert _traces(client, 1) == []
    # 缺口桶：不得有「撤成」，须有「回册」
    outcomes = [g["outcome"] for g in _gaps(client, 1)]
    assert "撤成" not in outcomes
    assert "回册" in outcomes
    # 回册后板仍是扳闩态：喂狗仍被闩挡（在途态未被悄悄放行）
    assert client.post("/api/节拍/喂狗", json={"board_id": 1}).status_code == 409
    assert _align_board(client, 1)["最近漏喂"]["status"] == "待补"


def test_force_failure_then_recover_and_retire_succeeds(client, set_policy):
    set_policy("force")
    client.post("/api/闩/扳闩", json={"board_id": 1, "reason": "超时未喂"})
    from app.services import retire as retire_mod

    calls = {"n": 0}
    real_debt = retire_mod._debt

    def failing_debt(conn, board_id):
        calls["n"] += 1
        if calls["n"] >= 2:
            return ([{"id": 999}], [])
        return real_debt(conn, board_id)

    with mock.patch.object(retire_mod, "_debt", side_effect=failing_debt):
        assert client.post("/api/板卡/1/撤册").status_code == 500
    # 回册后自然收口再撤
    for m in _open_miss(client, 1):
        client.post("/api/漏喂/关闭", json={"ledger_id": m["id"]})
    client.post("/api/闩/恢复", json={"board_id": 1})
    assert client.post("/api/板卡/1/撤册").status_code == 200
    assert 1 not in _registry_ids(client)


def test_repeat_retire_is_idempotent_replay(client, set_policy):
    set_policy("force")
    client.post("/api/闩/扳闩", json={"board_id": 2, "reason": "x"})
    assert client.post("/api/板卡/2/撤册").status_code == 200
    traces_first = _traces(client, 2)
    r = client.post("/api/板卡/2/撤册")
    assert r.status_code == 200
    assert r.json()["结论"].startswith("已撤")
    assert _traces(client, 2) == traces_first  # 不重复收口


# ---------------------------------------------------------------- lock race


def test_retire_and_feed_race_are_mutually_exclusive(client, set_policy):
    """退役持写锁期间，喂狗整笔阻塞；退役提交后喂狗才拿到锁并看到已撤。

    用事件把退役卡在事务内，确认喂狗不会半截插进退役窗口。
    """
    set_policy("force")
    from app.db import db
    from app.services import retire as retire_mod
    from app.services.common import now_iso

    in_tx = threading.Event()
    release = threading.Event()

    def held_retire(board_id: int) -> dict:
        with db(immediate=True) as conn:
            conn.execute("SELECT * FROM boards WHERE id=?", (board_id,)).fetchone()
            in_tx.set()
            assert release.wait(5), "测试未放行退役"
            # 在持锁事务内完成真实收口所需的软撤（模拟退役事务后段）
            conn.execute(
                "UPDATE boards SET retired_at=?, retire_mode='force' WHERE id=?",
                (now_iso(), board_id),
            )
        return {"结论": "撤成"}

    feed_result = {}
    feed_done = threading.Event()

    def feeder():
        from fastapi.testclient import TestClient
        from app.main import app

        feed_result["status"] = TestClient(app).post(
            "/api/节拍/喂狗", json={"board_id": 2, "source": "抢锁"}
        ).status_code
        feed_done.set()

    retire_done = threading.Event()

    def retirer_wrap():
        try:
            held_retire(2)
            feed_result["retire"] = 200
        except AssertionError as exc:
            feed_result["retire"] = f"err:{exc}"
        retire_done.set()

    with mock.patch.object(retire_mod, "db", db):
        retire_thread = threading.Thread(target=retirer_wrap)
        retire_thread.start()
        assert in_tx.wait(5), "退役未进入事务"

        feed_thread = threading.Thread(target=feeder)
        feed_thread.start()
        # 退役仍持锁，喂狗必须阻塞（不得完成）
        assert not feed_done.wait(0.6), "喂狗在退役事务内半截插队"
        release.set()
        retire_thread.join(10)
        feed_thread.join(10)

    assert retire_done.is_set()
    assert feed_done.is_set()
    assert feed_result["retire"] == 200
    assert feed_result["status"] == 409  # 拿到锁后看到的是已撤册，不是半截
    assert 2 not in _registry_ids(client)
    # 没有任何一拍落在退役窗口里
    assert all(t["source"] != "抢锁" for t in client.get("/api/节拍?board_id=2").json())


def test_feed_during_debt_is_open_but_retire_still_settles(client, set_policy):
    """强收流程中在途态仍可观察；强收后喂狗写口不再受理。"""
    set_policy("force")
    client.post("/api/闩/扳闩", json={"board_id": 3, "reason": "超时未喂"})
    # 在途时喂狗被扳闩挡
    assert client.post("/api/节拍/喂狗", json={"board_id": 3}).status_code == 409
    assert client.post("/api/板卡/3/撤册").status_code == 200
    # 撤后喂狗、扳闩、写口都不受理
    assert client.post("/api/节拍/喂狗", json={"board_id": 3}).status_code == 409
    assert client.post("/api/闩/扳闩", json={"board_id": 3}).status_code == 409
    assert client.post("/api/写口/试写", json={"board_id": 3, "payload": "x"}).status_code == 409


def test_window_side_read_before_and_after_force(client, set_policy):
    set_policy("force")
    client.post("/api/闩/扳闩", json={"board_id": 1, "reason": "超时未喂"})
    before = client.get("/api/对读").json()
    assert any(w["board_id"] == 1 for w in before["开窗投影"])
    assert any(m["board_id"] == 1 for m in before["待补漏喂"])
    assert client.post("/api/板卡/1/撤册").status_code == 200
    after = client.get("/api/对读").json()
    assert all(w["board_id"] != 1 for w in after["开窗投影"])
    assert all(m["board_id"] != 1 for m in after["待补漏喂"])
    # 强制收口痕与缺口桶落点自洽
    gaps = _gaps(client, 1)
    assert gaps[0]["outcome"] == "撤成"
    assert gaps[0]["open_miss_count"] >= 1
    assert gaps[0]["open_window_count"] >= 1
    traces = _traces(client, 1)
    assert all(t["retirement_id"] == gaps[0]["id"] for t in traces)


def test_write_port_rejected_during_open_window_then_force(client, set_policy):
    set_policy("force")
    client.post("/api/闩/扳闩", json={"board_id": 1, "reason": "超时未喂"})
    assert client.post("/api/写口/试写", json={"board_id": 1, "payload": "x"}).status_code == 409
    assert client.post("/api/板卡/1/撤册").status_code == 200
    # 撤后仍不受理
    assert client.post("/api/写口/试写", json={"board_id": 1, "payload": "x"}).status_code == 409
