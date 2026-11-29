import React, { useEffect, useState } from "react";
import { api } from "../api";

const POLICY_LABEL = {
  reject: "硬拒",
  force: "强制收口",
};

export default function Boards() {
  const [rows, setRows] = useState([]);
  const [retired, setRetired] = useState([]);
  const [gaps, setGaps] = useState([]);
  const [traces, setTraces] = useState([]);
  const [name, setName] = useState("新板");
  const [timeoutSec, setTimeoutSec] = useState(8);
  const [policy, setPolicy] = useState("reject");
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [lastRetire, setLastRetire] = useState(null);

  const load = async () => {
    setErr("");
    try {
      const [inRegister, all] = await Promise.all([
        api.boards(),
        api.boards(true),
      ]);
      setRows(inRegister);
      setRetired(all.filter((b) => b.retired_at));
      setGaps(await api.retirementGaps());
      setTraces(await api.closureTraces());
      const rules = await api.settings();
      const p = rules.find((s) => s.key === "retire_policy");
      if (p) setPolicy(p.value);
    } catch (e) {
      setErr(String(e.message || e));
    }
  };

  useEffect(() => {
    load();
  }, []);

  const savePolicy = async (value) => {
    setErr("");
    setMsg("");
    try {
      await api.setSetting({ key: "retire_policy", value });
      setPolicy(value);
      setMsg(`退役规矩已设为「${POLICY_LABEL[value]}」`);
    } catch (e) {
      setErr(String(e.message || e));
    }
  };

  const create = async () => {
    setErr("");
    setMsg("");
    try {
      await api.createBoard({ name, timeout_sec: Number(timeoutSec), note: "" });
      setMsg("已登记");
      await load();
    } catch (e) {
      setErr(String(e.message || e));
    }
  };

  const retire = async (id) => {
    setErr("");
    setMsg("");
    setLastRetire(null);
    try {
      const r = await api.retireBoard(id);
      setLastRetire({ ok: r.ok, body: r, id });
      setMsg(r.结论 === "撤成" ? `板#${id} 已撤（强制收口 ${r.强制收口?.待补漏喂 ?? 0} 漏喂 / ${r.强制收口?.开窗 ?? 0} 窗）` : `板#${id}：${r.结论}`);
    } catch (e) {
      setLastRetire({ ok: false, error: String(e.message || e), id });
      setErr(String(e.message || e));
    }
    await load();
  };

  return (
    <div className="page">
      <h1>板卡册</h1>
      <p className="sub">
        撤册必须与在途漏喂、开窗一起收口。硬拒：在途未清则整笔失败、板仍在册；强制收口：可拿掉板，但每条债务都要落强制收口痕，不得装成自然已补。
      </p>

      <div className="panel">
        <h3>退役规矩（二选一）</h3>
        <div className="row">
          <button className={policy === "reject" ? "" : "ghost"} onClick={() => savePolicy("reject")}>
            硬拒
          </button>
          <button className={policy === "force" ? "danger" : "ghost"} onClick={() => savePolicy("force")}>
            强制收口
          </button>
          <span className="mono" style={{ color: "#a89884" }}>
            当前：{POLICY_LABEL[policy] || policy}
          </span>
        </div>
        {err && <div className="err">{err}</div>}
        {msg && <div className="ok">{msg}</div>}
      </div>

      <div className="panel">
        <div className="row">
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="板名" />
          <input
            type="number"
            value={timeoutSec}
            onChange={(e) => setTimeoutSec(e.target.value)}
            style={{ width: 100 }}
          />
          <button onClick={create}>登记板卡</button>
          <button className="ghost" onClick={load}>
            刷新
          </button>
        </div>
      </div>

      <div className="panel">
        <h3>在册列表</h3>
        <table>
          <thead>
            <tr>
              <th>ID</th>
              <th>名称</th>
              <th>超时</th>
              <th>闩态</th>
              <th>世代</th>
              <th>最后喂狗</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id}>
                <td className="mono">{r.id}</td>
                <td>{r.name}</td>
                <td className="mono">{r.timeout_sec}s</td>
                <td>
                  <span className={`tag ${r.latch_state === "开闩" ? "open" : "tripped"}`}>{r.latch_state}</span>
                </td>
                <td className="mono">{r.feed_generation}</td>
                <td className="mono">{r.last_feed_at}</td>
                <td>
                  <button className="ghost" onClick={() => retire(r.id)}>
                    撤册
                  </button>
                </td>
              </tr>
            ))}
            {rows.length === 0 && (
              <tr>
                <td colSpan={7} style={{ color: "#a89884" }}>
                  无在册板
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      <div className="panel">
        <h3>退役缺口桶</h3>
        <table>
          <thead>
            <tr>
              <th>ID</th>
              <th>板</th>
              <th>板名</th>
              <th>规矩</th>
              <th>结论</th>
              <th>在途(漏/窗)</th>
              <th>仍在册</th>
              <th>详情</th>
            </tr>
          </thead>
          <tbody>
            {gaps.map((g) => (
              <tr key={g.id}>
                <td className="mono">{g.id}</td>
                <td className="mono">{g.board_id}</td>
                <td>{g.board_name}</td>
                <td>{POLICY_LABEL[g.policy] || g.policy}</td>
                <td>
                  <span className={`tag ${g.outcome === "撤成" || g.outcome === "已撤（重放）" ? "open" : "tripped"}`}>
                    {g.outcome}
                  </span>
                </td>
                <td className="mono">
                  {g.open_miss_count}/{g.open_window_count}
                </td>
                <td className="mono">{g.board_in_register ? "是" : "否"}</td>
                <td>{g.detail}</td>
              </tr>
            ))}
            {gaps.length === 0 && (
              <tr>
                <td colSpan={8} style={{ color: "#a89884" }}>
                  尚无退役记录
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      <div className="panel">
        <h3>强制收口痕</h3>
        <table>
          <thead>
            <tr>
              <th>ID</th>
              <th>退役#</th>
              <th>板</th>
              <th>对象</th>
              <th>对象ID</th>
              <th>原态 → 终态</th>
              <th>理由</th>
            </tr>
          </thead>
          <tbody>
            {traces.map((t) => (
              <tr key={t.id}>
                <td className="mono">{t.id}</td>
                <td className="mono">{t.retirement_id}</td>
                <td className="mono">{t.board_id}</td>
                <td>{t.target_kind}</td>
                <td className="mono">{t.target_id}</td>
                <td className="mono">
                  {t.from_status} → {t.to_status}
                </td>
                <td>{t.reason}</td>
              </tr>
            ))}
            {traces.length === 0 && (
              <tr>
                <td colSpan={7} style={{ color: "#a89884" }}>
                  无强制收口（自然收口或未退役）
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      <div className="panel">
        <h3>已撤册 · {retired.length}</h3>
        <table>
          <thead>
            <tr>
              <th>ID</th>
              <th>名称</th>
              <th>撤册时间</th>
              <th>规矩</th>
              <th>退役桶#</th>
            </tr>
          </thead>
          <tbody>
            {retired.map((b) => (
              <tr key={b.id}>
                <td className="mono">{b.id}</td>
                <td>{b.name}</td>
                <td className="mono">{b.retired_at}</td>
                <td>{POLICY_LABEL[b.retire_mode] || b.retire_mode}</td>
                <td className="mono">{b.retire_ref}</td>
              </tr>
            ))}
            {retired.length === 0 && (
              <tr>
                <td colSpan={5} style={{ color: "#a89884" }}>
                  无已撤册板
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
