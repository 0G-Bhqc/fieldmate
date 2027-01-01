"""结果核验：将实测结果对回预注册，给出 SUPPORTED / REFUTED / INCONCLUSIVE。"""

from __future__ import annotations

import json
import math
import os
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .binding import (
    ACCEPTED_RESULT_SCHEMAS,
    BindingError,
    ResultSchemaError,
    experiment_binding_problem,
    prereg_digest,
    reject_unknown_schema,
    resolve_file_binding,
)
from .prereg import Prereg

__all__ = [
    "ACCEPTED_RESULT_SCHEMAS", "BindingError", "HypothesisVerdict",
    "ResultSchemaError", "Verdict", "experiment_binding_problem",
    "verify", "verify_file", "verify_markdown",
]

KNOWN_EXPECTED = frozenset({"smaller", "larger", "equal", "exists_counterexample"})
_IDENTITY_SOLVERS = frozenset({"none", "identity", "no-op"})
_LENGTH_UNITS = ("length", "point_to_cloud_length", "analytic_unsigned_length")
_NON_LENGTH_METRICS = frozenset({
    "normal_err", "radius_drift", "volume_drift", "cross_layer_rate",
    "source_layer_cross_rate", "seconds",
})
_ICONS = {
    "SUPPORTED": "✅ SUPPORTED", "REFUTED": "❌ REFUTED",
    "INCONCLUSIVE": "⚠ INCONCLUSIVE", "UNTESTED": "· UNTESTED",
    "CONFIG_ERROR": "⛔ CONFIG_ERROR",
}


@dataclass
class HypothesisVerdict:
    id: str
    statement: str
    metric: str
    verdict: str = "UNTESTED"
    observed: str = ""
    reason: str = ""
    confound: str = ""
    recommended_action: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Verdict:
    prereg_id: str
    created: str
    backfilled: bool = False
    hypotheses: list[HypothesisVerdict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    status: str = "ok"
    binding: str = "unbound"

    @property
    def supported(self) -> list[str]:
        return [h.id for h in self.hypotheses if h.verdict == "SUPPORTED"]

    @property
    def refuted(self) -> list[str]:
        return [h.id for h in self.hypotheses if h.verdict == "REFUTED"]

    @property
    def inconclusive(self) -> list[str]:
        return [h.id for h in self.hypotheses if h.verdict == "INCONCLUSIVE"]

    def to_dict(self) -> dict[str, Any]:
        return {
            "prereg_id": self.prereg_id, "created": self.created,
            "backfilled": self.backfilled, "status": self.status, "binding": self.binding,
            "supported": self.supported, "refuted": self.refuted,
            "inconclusive": self.inconclusive,
            "hypotheses": [h.to_dict() for h in self.hypotheses], "notes": self.notes,
        }


def _split_compare(compare: str) -> tuple[str, str] | None:
    if not compare or " vs " not in compare:
        return None
    a, b = compare.split(" vs ", 1)
    return a.strip(), b.strip()


def _cmp(a: float, b: float, expected: str) -> bool:
    if expected == "smaller":
        return a < b
    if expected == "larger":
        return a > b
    if expected == "equal":
        return abs(a - b) <= 1e-9
    raise ValueError(f"未知比较符 {expected}")


def _parse_iso(s: str) -> tuple[datetime | None, str]:
    text = str(s).strip()
    if not text:
        return None, "invalid"
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None, "invalid"
    return (dt.replace(tzinfo=timezone.utc), "naive_as_utc") if dt.tzinfo is None else (dt, "aware")


def _compare_times(a: str, b: str) -> tuple[bool, list[str]]:
    da, na = _parse_iso(a)
    db, nb = _parse_iso(b)
    notes: list[str] = []
    if "naive_as_utc" in (na, nb):
        notes.append("无时区的时间按 UTC 解释，仅用于记录先后，不是外部可信时间证明。")
    if da is None or db is None:
        notes.append("时间无法解析，不据此判断是否事后补注册。")
        return False, notes
    return da < db, notes


def _as_number(value: Any) -> float:
    """拒绝 bool，避免 True 被隐式转换为 1.0。"""
    if isinstance(value, bool):
        raise TypeError("bool")
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str):
        return float(value.strip())
    raise TypeError(type(value).__name__)


def _index_rows(results: list[Any]) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for row in results:
        if isinstance(row, dict) and (name := str(row.get("solver", "")).strip()):
            grouped.setdefault(name.lower(), []).append(row)
    return grouped


def _failed(row: dict) -> bool:
    err = row.get("error")
    return err is not None and err != ""


def _identity_ready(grouped: dict[str, list[dict]], metric: str) -> bool:
    for name in _IDENTITY_SOLVERS:
        group = grouped.get(name) or []
        if not group:
            continue
        if len(group) != 1 or _failed(group[0]) or metric not in group[0]:
            return False
        try:
            return math.isfinite(_as_number(group[0][metric]))
        except (TypeError, ValueError):
            return False
    return False


def _resolution_ratios(metric: str, units: Any, rows: tuple[dict, dict],
                       values: tuple[float, float],
                       shared_floor: Any) -> tuple[list[float | None], str | None]:
    if not isinstance(units, dict):
        return [], "res_floor（metric_units 必须是指标到单位的映射）"
    m_unit = units.get(metric, "length")
    f_unit = units.get("res_floor", "length_half_voxel")
    if (metric in _NON_LENGTH_METRICS or m_unit not in _LENGTH_UNITS
            or f_unit not in (*_LENGTH_UNITS, "length_half_voxel")):
        return [], f"res_floor（`{metric}` 与分辨率下限必须使用长度单位）"
    floors = [r.get("res_floor") for r in rows]
    if all(f is None for f in floors):
        if shared_floor is None:
            return [], "res_floor（当前比较没有可用的分辨率下限）"
        floors = [shared_floor, shared_floor]
    ratios: list[float | None] = []
    for row, value, raw_floor in zip(rows, values, floors, strict=True):
        if raw_floor is None:
            ratios.append(None)
            continue
        try:
            floor = _as_number(raw_floor)
        except (TypeError, ValueError, OverflowError):
            floor = math.nan
        if not math.isfinite(floor) or floor < 0:
            return [], f"res_floor（`{row['solver']}` 的分辨率下限必须为有限非负数）"
        ratios.append(abs(value) / floor if floor > 0 else None)
    return ratios, None


def _one_row(grouped: dict[str, list[dict]], name: str) -> tuple[dict | None, str | None]:
    group = grouped.get(name.lower()) or []
    if not group:
        return None, None
    return (None, "duplicate") if len(group) > 1 else (group[0], None)


def _missing_evidence(pair: tuple[str, str], metric: str, ra: dict | None, rb: dict | None,
                      ra_problem: str | None = None, rb_problem: str | None = None) -> str:
    parts = []
    for name, row, problem in ((pair[0], ra, ra_problem), (pair[1], rb, rb_problem)):
        if problem == "duplicate":
            parts.append(f"求解器 `{name}` 重复出现，无法确定用哪一行")
        elif row is None:
            parts.append(f"没有求解器 `{name}`")
        elif _failed(row):
            parts.append(f"`{name}` 运行失败：{row.get('error')}")
        elif metric not in row:
            parts.append(f"`{name}` 缺少指标 `{metric}`")
    return "无法判定（缺结果不是否定证据）：" + "；".join(parts)


def _eval_counterexample(hv: HypothesisVerdict, meta: dict[str, Any]) -> None:
    ces = meta.get("counterexamples") or []
    hv.observed = f"counterexamples: {len(ces)} 条"
    if not ces:
        hv.verdict = "UNTESTED"
        hv.reason = "结果缺少 `counterexamples` 清单，无法判定「存在反例」（缺证据不是否定）。"
        hv.recommended_action = "补充清单后重核；否则改写为 smaller / larger / equal。"
        return
    detail = [
        f"{c.get('solver', '?')}/{c.get('metric', '?')}={c.get('value', '?')}"
        if isinstance(c, dict) else str(c)
        for c in ces[:5]
    ]
    hv.observed += "；" + "; ".join(detail)
    hv.verdict = "SUPPORTED"
    hv.reason = "结果提供了显式反例清单，「存在反例」主张成立"
    hv.recommended_action = "把反例逐条写入报告（附可复核出处）"


def _eval_hypothesis(h: dict[str, Any], grouped: dict[str, list[dict]], meta: dict[str, Any],
                     shared_floor: Any, noise_declared: bool) -> tuple[HypothesisVerdict, bool]:
    hv = HypothesisVerdict(id=h.get("id", "?"), statement=h.get("statement", ""),
                           metric=h.get("metric", ""))
    expected = h.get("expected", "")
    if not isinstance(expected, str) or expected not in KNOWN_EXPECTED:
        hv.verdict = "CONFIG_ERROR"
        hv.reason = f"比较符 `{expected}` 不合法（{' / '.join(sorted(KNOWN_EXPECTED))}）。"
        return hv, True
    if expected == "exists_counterexample":
        _eval_counterexample(hv, meta)
        return hv, False
    pair, metric = _split_compare(h.get("compare", "")), h.get("metric", "")
    if pair is None or not metric:
        hv.verdict = "UNTESTED"
        hv.reason = "无法定位比较对象（`compare` 需为 'A vs B'）或未指定指标"
        return hv, False
    ra, ra_p = _one_row(grouped, pair[0])
    rb, rb_p = _one_row(grouped, pair[1])
    if (ra_p or rb_p or ra is None or rb is None
            or _failed(ra) or _failed(rb) or metric not in ra or metric not in rb):
        hv.verdict = "UNTESTED"
        hv.reason = _missing_evidence(pair, metric, ra, rb, ra_p, rb_p)
        return hv, False
    try:
        a, b = _as_number(ra[metric]), _as_number(rb[metric])
    except (TypeError, ValueError):
        hv.verdict = "UNTESTED"
        hv.reason = f"`{metric}` 实测值不是数值（{ra[metric]!r} / {rb[metric]!r}），无法判定"
        return hv, False
    if not math.isfinite(a) or not math.isfinite(b):
        hv.verdict = "INCONCLUSIVE"
        hv.reason = f"`{metric}` 出现 NaN/Inf 发散（{pair[0]}={a} / {pair[1]}={b}）"
        hv.recommended_action = "检查 CFL 条件、时间步长或刚性系数设置。"
        return hv, False

    use_abs = bool(h.get("abs")) or ("|" in (h.get("statement", "") + h.get("falsification", "")))
    ca, cb = (abs(a), abs(b)) if use_abs else (a, b)
    hv.observed = f"{metric}: {pair[0]}={a:.6g} vs {pair[1]}={b:.6g}" + (
        f"　（按绝对值比较：{ca:.6g} vs {cb:.6g}）" if use_abs else "")
    ok = _cmp(ca, cb, expected)

    floor_confound, floor_ratio, missing = "", None, []
    for req in (h.get("support_required") or []):
        if req == "res_floor":
            ratios, prob = _resolution_ratios(
                metric, meta.get("metric_units", {}), (ra, rb), (a, b), shared_floor)
            if prob:
                missing.append(prob)
                continue
            floor_ratio = max((r for r in ratios if r is not None), default=None)
            if floor_ratio is not None and floor_ratio <= 1.5:
                floor_confound = f"误差均在各自 res_floor 1.5 倍以内（最大比值 {floor_ratio:.2f}）"
            elif use_abs and ratios[0] is not None and ratios[0] <= 1.5:
                floor_confound = f"`{pair[0]}` 误差在 res_floor 1.5 倍以内（{ratios[0]:.2f}）"
        elif req == "identity_baseline" and not _identity_ready(grouped, metric):
            missing.append("identity_baseline（恒等基线缺失、重复、失败或指标非有限）")
        elif req == "noise_model" and not noise_declared:
            missing.append("noise_model（结果未声明噪声模型）")

    if floor_confound:
        hv.verdict, hv.confound = "INCONCLUSIVE", floor_confound
        hv.reason = f"方向{'成立' if ok else '不成立'}，但受分辨率下限支配：{floor_confound}。"
        hv.recommended_action = "如实报告负结果与 res_floor；提高点密度后重测。"
    elif missing:
        hv.verdict, hv.confound = "INCONCLUSIVE", "；".join(missing)
        hv.reason = f"方向{'成立' if ok else '不成立'}，但缺失必要对照：{hv.confound}。"
        hv.recommended_action = "补齐缺失对照（恒等基线 / res_floor / 噪声模型声明）后重核。"
    else:
        hv.verdict = "SUPPORTED" if ok else "REFUTED"
        hv.reason = f"预注册方向{'成立' if ok else '不成立'}，且无已知混淆因素可解释" + (
            f"；最大 res_floor 比值 {floor_ratio:.1f}" if floor_ratio is not None else "")
        hv.recommended_action = ("保留为支持性证据并报告效应量" if ok
                                 else "如实记录负结果；排查 D-REP-* 实现缺陷，不要改指标或换基线。")
    return hv, False


def verify(prereg: Prereg | dict[str, Any], results: list[dict[str, Any]],
           meta: dict[str, Any] | None = None) -> Verdict:
    d = prereg.to_dict() if isinstance(prereg, Prereg) else prereg
    meta = meta or {}
    v = Verdict(prereg_id=d.get("id", "?"), created=d.get("created", ""),
                binding=str(meta.get("binding") or "unbound"))
    if (rc := meta.get("created")) and d.get("created"):
        v.backfilled, t_notes = _compare_times(str(rc), str(d["created"]))
        v.notes.extend(t_notes)
        if v.backfilled:
            v.notes.append(f"⚠ 结果时间 `{rc}` 早于预注册时间 `{d['created']}`（事后补注册）。")
    if meta.get("created_source") == "file_mtime":
        v.notes.append("结果时间来自本机文件 mtime，不是外部可信时间证明。")
    if meta.get("binding_problem"):
        v.notes.append(str(meta["binding_problem"]))
    if v.binding == "unverified":
        v.notes.append("结果未声明预注册 SHA-256，绑定状态为 unverified。")
    if v.binding == "mismatch":
        v.status = "binding_mismatch"
        reason = "预注册绑定失败，拒绝出具科学判定。" + (
            f" {meta.get('binding_problem')}" if meta.get("binding_problem") else "")
        v.hypotheses = [
            HypothesisVerdict(id=h.get("id", "?"), statement=h.get("statement", ""),
                              metric=h.get("metric", ""), verdict="UNTESTED", reason=reason)
            for h in d.get("hypotheses", [])]
        if not v.hypotheses:
            v.notes.append("预注册里没有任何假设")
        return v

    grouped = _index_rows(results)
    has_row_floors = any(isinstance(r, dict) and r.get("res_floor") is not None for r in results)
    shared_floor = None if has_row_floors else meta.get("res_floor")
    noise_declared = bool(meta.get("noise") or meta.get("noise_model"))
    for h in d.get("hypotheses", []):
        hv, is_cfg_err = _eval_hypothesis(h, grouped, meta, shared_floor, noise_declared)
        if is_cfg_err:
            v.status = "config_error"
        v.hypotheses.append(hv)
    if not v.hypotheses:
        v.notes.append("预注册里没有任何假设")
    if v.supported and v.refuted:
        v.notes.append("出现部分支持、部分推翻的混合结果，应分别陈述。")
    if v.status == "ok" and not (v.supported or v.refuted or v.inconclusive):
        v.notes.append("没有任何假设得到判定：检查结果数据是否完整")
    return v


def verify_file(prereg_path: str | Path, results_path: str | Path,
                meta: dict[str, Any] | None = None, *, strict: bool = False) -> Verdict:
    raw, digest = prereg_digest(prereg_path)
    d = json.loads(raw.decode("utf-8"))
    res = json.loads(Path(results_path).read_text(encoding="utf-8"))
    reject_unknown_schema(res)
    rows = res["rows"] if isinstance(res, dict) and "rows" in res else res
    m = dict(meta or {})
    if isinstance(res, dict):
        for k in ("res_floor", "noise", "created", "solver", "solvers",
                  "metric_units", "counterexamples"):
            if k in res:
                m.setdefault(k, res[k])
    if "created" not in m:
        ts = os.path.getmtime(str(results_path))
        m["created"] = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        m["created_source"] = "file_mtime"
    else:
        m.setdefault("created_source", "result")
    m["binding"], problem = resolve_file_binding(d, res, digest, strict=strict)
    if problem:
        m["binding_problem"] = problem
    return verify(d, rows, m)


def _md(s: Any) -> str:
    return str(s).replace("|", "\\|").replace("\n", " ")


def verify_markdown(v: Verdict, d: dict[str, Any]) -> str:
    L = ["## 结果核验（对照预注册）\n", f"> 预注册 `{v.prereg_id}`　注册于 `{v.created}`\n"]
    if v.backfilled:
        L.append("> ⚠ 事后补注册——记录中的结果时间早于预注册。\n")
    if v.binding == "mismatch" or v.status == "binding_mismatch":
        L.append("> 未出具科学判定：预注册绑定失败。\n")
    elif v.binding == "unverified":
        L.append("> 预注册摘要未声明，绑定状态为 unverified。\n")
    elif v.status == "config_error":
        L.append("> 存在配置错误。配置错误不是假设被推翻。\n")
    L.append(f"**主张**：{_md(d.get('claim', ''))}\n")
    L.append(f"**结论**：✅ {len(v.supported)}  ❌ {len(v.refuted)}  ⚠ {len(v.inconclusive)}\n")
    L.append("| # | 假设 | 判定 | 实测 | 说明 |\n|---|---|---|---|---|")
    for h in v.hypotheses:
        L.append(f"| {_md(h.id)} | {_md(h.statement)} | {_ICONS.get(h.verdict, h.verdict)} "
                 f"| {_md(h.observed or '-')} | {_md(h.reason or '-')} |")
    L.append("\n### 下一步建议\n")
    L.extend(f"- **{h.id}**（{_ICONS.get(h.verdict, h.verdict)}）：{h.recommended_action}"
             for h in v.hypotheses if h.recommended_action)
    if v.notes:
        L.append("\n### 附加提醒\n")
        L.extend(f"- {n}" for n in v.notes)
    return "\n".join(L)
