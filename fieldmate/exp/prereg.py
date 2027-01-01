"""实验预注册（pre-registration）：在执行前锁定主张、认输条件与必要对照。"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

__all__ = ["Hypothesis", "Prereg", "validate", "load", "save", "new_template",
           "SUPPORT_TOKENS", "EXPECTED_OPS"]

REQUIRED_TOP = ["id", "created", "claim", "hypotheses", "confounds"]
SUPPORT_TOKENS = ["被推翻", "不成立", "视为失败", "证伪", "反驳", "falsif"]
EXPECTED_OPS = ("smaller", "larger", "equal", "exists_counterexample")

CONFOUND_GUARDS: dict[str, dict[str, str]] = {
    "res_floor": {
        "why": "体素化/网格类 PDE 方法的几何精度受 h/2 下限限制；"
               "误差 <= res_floor 时无法用于方法间优劣比较。",
        "required_when": "结论涉及网格/体素方法与非网格方法的精度比较",
        "check": "results 中的 res_floor 存在，且比较涉及的误差 > res_floor",
    },
    "identity_baseline": {
        "why": "不做任何处理的恒等基线；缺失时无法区分指标变化来自方法还是数据本身。",
        "required_when": "任何有监督/无监督评测",
        "check": "results 的 solver 列表中包含 none / identity",
    },
    "noise_model": {
        "why": "噪声统计性质（零均值/独立/有偏）决定结论可否迁移。",
        "required_when": "跨方法比较在含噪数据上的表现",
        "check": "results 显式记录了噪声模型及其统计假设",
    },
}


@dataclass
class Hypothesis:
    id: str
    statement: str
    metric: str
    expected: str             # smaller | larger | equal | exists_counterexample
    falsification: str
    support_required: list[str] = field(default_factory=list)
    compare: str = ""
    note: str = ""
    abs: bool = False
    observed_default: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_HYP_FIELDS = frozenset(Hypothesis.__dataclass_fields__)


@dataclass
class Prereg:
    id: str
    created: str
    claim: str
    hypotheses: list[Hypothesis]
    confounds: list[str] = field(default_factory=list)
    mechanism: str = ""
    backend: str = ""
    reproduce: dict[str, Any] = field(default_factory=dict)
    status: str = "registered"

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["hypotheses"] = [h.to_dict() for h in self.hypotheses]
        return d

    @staticmethod
    def _hypothesis_from_dict(h: dict[str, Any]) -> Hypothesis:
        return Hypothesis(**{k: v for k, v in h.items() if k in _HYP_FIELDS})

    @staticmethod
    def from_dict(d: dict[str, Any]) -> Prereg:
        hs = [Prereg._hypothesis_from_dict(h) for h in d.get("hypotheses", [])]
        return Prereg(
            id=d["id"], created=d["created"], claim=d["claim"],
            hypotheses=hs, confounds=d.get("confounds", []),
            mechanism=d.get("mechanism", ""), backend=d.get("backend", ""),
            reproduce=d.get("reproduce", {}), status=d.get("status", "registered"),
        )


def _iso_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_template(pid: str = "exp-001") -> dict[str, Any]:
    """生成通用预注册模板（method_a vs baseline_b）。"""
    return {
        "id": pid,
        "created": _iso_now(),
        "status": "registered",
        "claim": "method_a 在目标指标上优于 baseline_b",
        "mechanism": "在此填写预期起作用的机制说明",
        "hypotheses": [
            {
                "id": "H1",
                "statement": "|primary_metric(method_a)| < |primary_metric(baseline_b)|",
                "metric": "primary_metric",
                "compare": "method_a vs baseline_b",
                "expected": "smaller",
                "falsification": "若 |primary_metric(method_a)| >= "
                                 "|primary_metric(baseline_b)|，H1 被推翻",
                "support_required": ["identity_baseline"],
            },
            {
                "id": "H2",
                "statement": "method_a 的几何误差不劣于 baseline_b",
                "metric": "error",
                "compare": "method_a vs baseline_b",
                "expected": "smaller",
                "falsification": "若 error(method_a) > error(baseline_b)，H2 被推翻",
                "support_required": ["res_floor"],
                "note": "涉及网格或体素方法时，须先检查 res_floor 再下结论。",
            },
        ],
        "confounds": ["分辨率", "噪声模型", "样本密度"],
        "backend": "",
        "reproduce": {"cmd": "", "seed": 0},
    }


def save(prereg: Prereg | dict[str, Any], path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    d = prereg.to_dict() if isinstance(prereg, Prereg) else prereg
    p.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def load(path: str | Path) -> Prereg:
    return Prereg.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


def validate(d: dict[str, Any], results: dict[str, Any] | None = None) -> list[str]:
    """校验预注册是否合格。返回问题列表（空表示合格）。"""
    problems: list[str] = []
    if not isinstance(d, dict):
        return [f"预注册顶层必须是 JSON 对象，收到 {type(d).__name__}"]

    for k in REQUIRED_TOP:
        if not d.get(k):
            problems.append(f"缺少必填字段 `{k}`")
    if d.get("created") and (
        not isinstance(d["created"], str)
        or not re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$", d["created"])
    ):
        problems.append(
            "`created` 必须是 ISO8601 UTC（如 2026-10-02T16:00:00Z），"
            "它是「先注册后执行」的时间字段"
        )

    raw_hs = d.get("hypotheses")
    if raw_hs is not None and not isinstance(raw_hs, list):
        problems.append("`hypotheses` 必须是数组")
    hs = raw_hs if isinstance(raw_hs, list) else []
    if not hs:
        problems.append("没有任何假设 —— 没有假设就没有可证伪的主张")

    for i, h in enumerate(hs, 1):
        if not isinstance(h, dict):
            problems.append(f"假设 #{i} 必须是对象，收到 {type(h).__name__}")
            continue
        tag = h.get("id") or f"#{i}"
        for k in ("statement", "metric", "expected", "falsification"):
            if not h.get(k):
                problems.append(f"假设 {tag} 缺少 `{k}`")
        fz = h.get("falsification", "")
        if fz and not any(t in fz for t in SUPPORT_TOKENS):
            problems.append(
                f"假设 {tag} 的 `falsification` 没有明确的认输措辞"
                f"（需包含 {'/'.join(SUPPORT_TOKENS)} 之一）"
            )
        expected = h.get("expected")
        if not isinstance(expected, str) or expected not in EXPECTED_OPS:
            problems.append(
                f"假设 {tag} 的 `expected` 必须是合法比较符（{' / '.join(EXPECTED_OPS)}），"
                f"收到 {type(expected).__name__}：{expected!r}"
            )
        required = h.get("support_required") or []
        if not isinstance(required, list):
            problems.append(f"假设 {tag} 的 `support_required` 必须是数组")
            required = []
        for req in required:
            if req not in CONFOUND_GUARDS:
                problems.append(f"假设 {tag} 引用了未知对照项 `{req}`")

    valid_hs = [h for h in hs if isinstance(h, dict)]
    claim = d.get("claim", "")
    txt = (claim if isinstance(claim, str) else str(claim)) + " " + " ".join(
        str(h.get("statement", "")) for h in valid_hs
    )
    if re.search(r"(精度|误差|chamfer|cd|优于|更好|更准)", txt, re.I):
        need_res = any(
            "res_floor" in (h.get("support_required") or [])
            for h in valid_hs
            if isinstance(h.get("support_required") or [], list)
        )
        if not need_res:
            problems.append(
                "主张涉及方法精度比较，但没有任何假设要求 `res_floor` 对照。"
                "网格/体素化 PDE 方法的误差可能由分辨率而非方法本身决定。"
            )

    if results is not None:
        problems += _check_controls(d, results)
    return problems


def _check_controls(d: dict[str, Any], results: Any) -> list[str]:
    p: list[str] = []
    if isinstance(results, list):
        results = {"rows": results}
    if not isinstance(results, dict):
        return p
    rows = results.get("rows") or []
    solvers = [str(r.get("solver", "")).lower() for r in rows if isinstance(r, dict)]
    if not solvers:
        solvers = [str(s).lower() for s in (results.get("solver") or results.get("solvers") or [])]
    has_none = any(s in ("none", "identity", "no-op") for s in solvers)
    noise = results.get("noise") or results.get("noise_model")

    for h in d.get("hypotheses", []):
        for req in (h.get("support_required") or []):
            g = CONFOUND_GUARDS.get(req)
            if g is None:
                p.append(
                    f"假设 {h.get('id')} 引用了未知对照项 `{req}`"
                    f"（合法值：{', '.join(sorted(CONFOUND_GUARDS))}）"
                )
                continue
            if req == "identity_baseline" and not has_none:
                p.append(f"假设 {h.get('id')} 要求 `{req}`，但结果里没有恒等变换基线。")
            if (
                req == "res_floor"
                and results.get("res_floor") is None
                and not any(isinstance(r, dict) and r.get("res_floor") is not None for r in rows)
            ):
                p.append(f"假设 {h.get('id')} 要求 `{req}`，但结果里没有该字段。{g['why']}")
            if req == "noise_model" and not noise:
                p.append(f"假设 {h.get('id')} 要求 `{req}`，但结果里没有记录噪声模型。")
    if not d.get("confounds"):
        p.append("没有列出 confound —— 至少说明可能影响结论的因素。")
    return p


def _esc_md(s: Any) -> str:
    return str(s).replace("|", "\\|").replace("\n", " ")


def prereg_markdown(d: dict[str, Any], problems: list[str]) -> str:
    L = [
        "## 预注册校验\n",
        f"> `{d.get('id')}` 注册于 `{d.get('created')}` 状态 `{d.get('status', 'registered')}`\n",
        f"**主张**：{d.get('claim', '(未填)')}\n",
    ]
    if d.get("mechanism"):
        L.append(f"**机制**：{d['mechanism']}\n")
    L.append("| # | 假设 | 指标 | 预期方向 | 认输条件 | 必需对照 |")
    L.append("|---|---|---|---|---|---|")
    for i, h in enumerate(d.get("hypotheses", []), 1):
        L.append("| {} | {} | `{}` | {} | {} | {} |".format(
            h.get("id", i), _esc_md(h.get("statement", "")), h.get("metric", ""),
            h.get("expected", ""), _esc_md(h.get("falsification", "")),
            ", ".join(f"`{x}`" for x in (h.get("support_required") or [])) or "-",
        ))
        if h.get("note"):
            L.append(f"| | | | | *注：{_esc_md(h['note'])}* | |")
    L.append(f"\n**已声明的混淆因素**：{', '.join(d.get('confounds', [])) or '(未填)'}\n")
    if problems:
        L.append(f"### ❌ 不合格（{len(problems)} 项）——不要开始跑实验\n")
        L.extend(f"- {x}" for x in problems)
    else:
        L.append("### ✅ 合格，可以开始执行\n")
    return "\n".join(L)
