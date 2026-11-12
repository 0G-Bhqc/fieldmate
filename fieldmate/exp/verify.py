"""结果核验：把实测结果对回预注册，给出 SUPPORTED / REFUTED / INCONCLUSIVE

三种结论的区别是本模块的核心价值
----------------------------------
    SUPPORTED      预注册的方向成立
    REFUTED        预注册的方向不成立，**且没有混淆因素能解释它** → 主张被推翻，如实写进论文
    INCONCLUSIVE   方向不成立，**但存在已知混淆因素** → 现有实验**无法区分**
                    「方法更差」与「实验设置不足」

第三种最容易被糊弄过去。真实案例（本项目自己的 pfdenoise 基准）：
    预注册 H2：相场在 Chamfer 上不劣于拉普拉斯
    实测：相场 CD 0.0807 vs 拉普拉斯 0.0160，差 5 倍
    朴素读法：H2 被推翻，相场更差 → 发论文说「相场不行」
    本模块读法：CFL/CFL—— 相场是体素化方法，其误差下限 res_floor ≈ h/2，
                而报告误差已接近该量级，因此「差 5 倍」既可能是方法更差、
                也可能是分辨率不足，**当前实验无法区分**。
                正确动作：报告负结果 + 报告 res_floor + 补一个高密度实验再判。
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .prereg import Prereg

__all__ = ["Verdict", "HypothesisVerdict", "ResultSchemaError", "BindingError",
           "ACCEPTED_RESULT_SCHEMAS", "verify", "verify_file", "verify_markdown"]

# 比较符写错是配置错误。不能落到 _cmp 的默认 False，再被写成 REFUTED。
KNOWN_EXPECTED = frozenset({
    "pf_smaller", "pf_larger", "equal", "exists_counterexample",
})
_IDENTITY_SOLVERS = frozenset({"none", "identity", "no-op"})
_LENGTH_UNITS = ("length", "point_to_cloud_length", "analytic_unsigned_length")
_NON_LENGTH_METRICS = frozenset({
    "normal_err", "radius_drift", "volume_drift", "cross_layer_rate",
    "source_layer_cross_rate", "seconds",
})
# 矩阵单元是「父实验 / 噪声 / seed-整数」。父 id 相等才算同一预注册的子实验。
_CELL_TAIL = re.compile(r"^[A-Za-z0-9_]+/seed-[0-9]+$")

# 缺省 schema 的旧示例仍可核验。声明了 schema 就必须是这一版。
ACCEPTED_RESULT_SCHEMAS = frozenset({
    "pfdenoise.fieldmate.results/1",
    "pfdenoise.fieldmate.results/2",
})


class ResultSchemaError(ValueError):
    """结果声明了当前核验器不认识的 schema。此时不得给出 SUPPORTED。"""


class BindingError(ValueError):
    """严格模式下结果没有预注册摘要。此时不得给出科学判定。"""


@dataclass
class HypothesisVerdict:
    id: str
    statement: str
    metric: str
    verdict: str = "UNTESTED"         # SUPPORTED / REFUTED / INCONCLUSIVE / UNTESTED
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
    backfilled: bool = False            # 结果早于预注册 = 事后补注册
    hypotheses: list[HypothesisVerdict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    # ok：可以读科学判定。config_error / binding_mismatch：不得当成支持或推翻。
    status: str = "ok"
    # matched / unverified / mismatch / unbound（内存入口没有文件字节）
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
        return {"prereg_id": self.prereg_id, "created": self.created,
                "backfilled": self.backfilled, "status": self.status,
                "binding": self.binding, "supported": self.supported,
                "refuted": self.refuted, "inconclusive": self.inconclusive,
                "hypotheses": [h.to_dict() for h in self.hypotheses],
                "notes": self.notes}


def _split_compare(compare: str) -> tuple[str, str] | None:
    """解析 'pf_ac_fidelity vs laplacian' -> ('pf_ac_fidelity','laplacian')。"""
    if not compare or " vs " not in compare:
        return None
    a, b = compare.split(" vs ", 1)
    return a.strip(), b.strip()


def _cmp(a: float, b: float, expected: str) -> bool:
    if expected == "pf_smaller":
        return a < b
    if expected == "pf_larger":
        return a > b
    if expected == "equal":
        return abs(a - b) <= 1e-9
    raise ValueError(f"未知比较符 {expected}")


def _parse_iso(s: str) -> tuple[datetime | None, str]:
    """返回 (时刻, 标注)。无时区按 UTC 解释；非法日期不参与先后比较。"""
    text = str(s).strip()
    if not text:
        return None, "invalid"
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None, "invalid"
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc), "naive_as_utc"
    return dt, "aware"


def _compare_times(a: str, b: str) -> tuple[bool, list[str]]:
    """只比较能解析的时刻。非法日期不再退回字符串序，避免误判事后补注册。"""
    da, na = _parse_iso(a)
    db, nb = _parse_iso(b)
    notes: list[str] = []
    if "naive_as_utc" in (na, nb):
        notes.append("无时区的时间按 UTC 解释，只用于记录先后，不是外部可信时间证明。")
    if da is None or db is None:
        notes.append(
            "时间无法解析，不据此判断是否事后补注册。"
            "记录中的时间和本机 mtime 都只是来源信息，不是外部可信时间证明。")
        return False, notes
    return da < db, notes


def _as_number(value: Any) -> float:
    """布尔值是 int 的子类，float(True) 会变成 1。这里明确拒绝。"""
    if isinstance(value, bool):
        raise TypeError("bool")
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        return float(value.strip())
    raise TypeError(type(value).__name__)


def _index_rows(results: list[Any]) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for row in results:
        if not isinstance(row, dict):
            continue
        name = str(row.get("solver", "")).strip()
        if not name:
            continue
        grouped.setdefault(name.lower(), []).append(row)
    return grouped


def _failed(row: dict) -> bool:
    if "error" not in row:
        return False
    err = row.get("error")
    return err is not None and err != ""


def _identity_ready(grouped: dict[str, list[dict]], metric: str) -> bool:
    """恒等基线要这一行真的跑成，并且当前指标是有限数值。只看到名字不算齐备。"""
    for name in _IDENTITY_SOLVERS:
        group = grouped.get(name) or []
        if not group:
            continue
        if len(group) != 1 or _failed(group[0]) or metric not in group[0]:
            return False
        try:
            value = _as_number(group[0][metric])
        except (TypeError, ValueError):
            return False
        return math.isfinite(value)
    return False


def _resolution_ratios(
    metric: str, units: Any, rows: tuple[dict, dict], values: tuple[float, float],
    shared_floor: Any,
) -> tuple[list[float | None], str | None]:
    if not isinstance(units, dict):
        return [], "res_floor（metric_units 必须是指标到单位的映射）"
    metric_unit = units.get(metric, "length")
    floor_unit = units.get("res_floor", "length_half_voxel")
    if (metric in _NON_LENGTH_METRICS or metric_unit not in _LENGTH_UNITS
            or floor_unit not in (*_LENGTH_UNITS, "length_half_voxel")):
        return [], f"res_floor（`{metric}` 与分辨率下限必须使用长度单位）"

    floors = [row.get("res_floor") for row in rows]
    if all(floor is None for floor in floors):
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


def _norm_sha256(value: str) -> str:
    text = value.strip().lower()
    if text.startswith("sha256:"):
        text = text[7:]
    return text


def _declared_prereg_sha(res: Any) -> str | None:
    if not isinstance(res, dict):
        return None
    direct = res.get("prereg_sha256")
    if isinstance(direct, str) and direct.strip():
        return direct
    prereg = res.get("prereg")
    if isinstance(prereg, dict):
        nested = prereg.get("sha256")
        if isinstance(nested, str) and nested.strip():
            return nested
    return None


def experiment_binding_problem(prereg_id: str | None, experiment_id: str | None) -> str | None:
    """父实验 id 与 `父实验/噪声/seed-N` 都合法。其他写法不能靠字符串相等放行。"""
    if not experiment_id:
        return None
    parent = str(prereg_id or "").strip()
    child = str(experiment_id).strip()
    if not parent:
        return "结果声明了 experiment_id，预注册没有 id"
    if child == parent:
        return None
    prefix = parent + "/"
    if child.startswith(prefix) and _CELL_TAIL.fullmatch(child[len(prefix):]):
        return None
    return f"experiment_id `{child}` 不属于预注册 `{parent}` 的矩阵单元"


def verify(prereg: Prereg | dict[str, Any], results: list[dict[str, Any]],
           meta: dict[str, Any] | None = None) -> Verdict:
    """把结果对回预注册。

    results: [{solver, chamfer, radius_drift, res_floor, ...}, ...]
    meta:    {created: ISO 时间, res_floor: float, noise: str, metric_units: dict, ...}
    行内 res_floor 优先。顶层 res_floor 兼容只记录一个下限的旧结果。
    """
    d = prereg.to_dict() if isinstance(prereg, Prereg) else prereg
    meta = meta or {}
    v = Verdict(prereg_id=d.get("id", "?"), created=d.get("created", ""),
                binding=str(meta.get("binding") or "unbound"))

    # 事后补注册检测：结果时间早于预注册时间 -> 不可信。
    # 无法解析的日期不参与比较。mtime 和记录时间都只是来源，不是外部证明。
    rc = meta.get("created")
    if rc and d.get("created"):
        v.backfilled, time_notes = _compare_times(str(rc), str(d["created"]))
        v.notes.extend(time_notes)
        if v.backfilled:
            v.notes.append(
                f"⚠ 结果时间 `{rc}` **早于**预注册时间 `{d['created']}` —— "
                f"这是**事后补注册**。审稿人一眼能看出来，整篇的可信度都要打折。"
                "这个比较只使用记录中的时间，不是外部可信时间证明。")
    if meta.get("created_source") == "file_mtime":
        v.notes.append("结果时间来自本机文件 mtime，只记录来源，不是外部可信时间证明。")
    if meta.get("binding_problem"):
        v.notes.append(str(meta["binding_problem"]))
    if v.binding == "unverified":
        v.notes.append(
            "结果没有声明预注册 SHA-256，绑定状态为 unverified。"
            "兼容模式仍核验，这不是内容已绑定的证明。")
    if v.binding == "mismatch":
        v.status = "binding_mismatch"
        reason = ("预注册绑定失败，拒绝出具科学判定。"
                  + (f" {meta.get('binding_problem')}" if meta.get("binding_problem") else ""))
        for h in d.get("hypotheses", []):
            hv = HypothesisVerdict(id=h.get("id", "?"), statement=h.get("statement", ""),
                                   metric=h.get("metric", ""), verdict="UNTESTED", reason=reason)
            v.hypotheses.append(hv)
        if not v.hypotheses:
            v.notes.append("预注册里没有任何假设，等于没有验证计划")
        return v

    grouped = _index_rows(results)
    # pfdenoise 顶层字段也可能是行内下限的汇总，不能用于其他求解器。
    has_row_floors = any(
        isinstance(row, dict) and row.get("res_floor") is not None for row in results
    )
    shared_floor = None if has_row_floors else meta.get("res_floor")

    noise_declared = bool(meta.get("noise") or meta.get("noise_model"))

    for h in d.get("hypotheses", []):
        hv = HypothesisVerdict(id=h.get("id", "?"), statement=h.get("statement", ""),
                               metric=h.get("metric", ""))
        expected = h.get("expected", "")
        if not isinstance(expected, str) or expected not in KNOWN_EXPECTED:
            hv.verdict = "CONFIG_ERROR"
            hv.reason = (f"比较符 `{expected}` 不是合法取值"
                         f"（{' / '.join(sorted(KNOWN_EXPECTED))}）。"
                         "这是配置错误，不是假设被推翻。")
            v.status = "config_error"
            v.hypotheses.append(hv)
            continue

        # 「存在反例」型假设：判定材料是结果 meta 里显式给出的反例清单，
        # 不是 A vs B 两个数的比较。早先版本落进通用比较路径，_cmp 对它
        # 返回 False —— 这类假设不看数据必被判 REFUTED（validate 认、
        # verify 判死，两模块契约脱节）。按本模块原则「缺证据不是否定证据」：
        # 没有反例清单时判 UNTESTED，并说清怎么提供。
        if h.get("expected") == "exists_counterexample":
            ces = meta.get("counterexamples") or []
            hv.observed = f"counterexamples: {len(ces)} 条"
            if ces:
                # 条目形状宽容：dict 取字段，其他类型原样展示（垃圾进不出 crash）
                detail = []
                for c in ces[:5]:
                    if isinstance(c, dict):
                        detail.append(f"{c.get('solver', '?')}/{c.get('metric', '?')}"
                                      f"={c.get('value', '?')}")
                    else:
                        detail.append(str(c))
                hv.observed += "；" + "; ".join(detail)
                hv.verdict = "SUPPORTED"
                hv.reason = "结果提供了显式反例清单，「存在反例」主张成立"
                hv.recommended_action = ("把反例逐条写进论文（带可复核出处），"
                                         "不要只报一个计数")
            else:
                hv.verdict = "UNTESTED"
                hv.reason = ("结果里没有 `counterexamples` 清单，无法判定「存在反例」"
                             "（缺证据不是否定证据）。请在结果 meta 提供 "
                             "counterexamples: [{solver, metric, value, note}, ...]")
                hv.recommended_action = ("补充反例清单后重新核验；"
                                         "若确认不存在反例，请把假设改写为 "
                                         "pf_smaller / pf_larger / equal 之一")
            v.hypotheses.append(hv)
            continue

        pair = _split_compare(h.get("compare", ""))
        metric = h.get("metric", "")
        if pair is None or not metric:
            hv.verdict = "UNTESTED"
            hv.reason = "无法定位比较对象（`compare` 需为 'A vs B' 格式）或未指定指标"
            v.hypotheses.append(hv)
            continue
        ra, ra_problem = _one_row(grouped, pair[0])
        rb, rb_problem = _one_row(grouped, pair[1])
        unavailable = (
            ra_problem or rb_problem or ra is None or rb is None
            or _failed(ra) or _failed(rb)
            or metric not in ra or metric not in rb
        )
        if unavailable:
            hv.verdict = "UNTESTED"
            hv.reason = _missing_evidence(pair, metric, ra, rb, ra_problem, rb_problem)
            v.hypotheses.append(hv)
            continue
        try:
            a, b = _as_number(ra[metric]), _as_number(rb[metric])
        except (TypeError, ValueError):
            # 极端输入防御：指标值是字符串/None/嵌套结构时给出可读的
            # UNTESTED，而不是让 float() 的 traceback 直接炸穿 CLI
            hv.verdict = "UNTESTED"
            hv.reason = (f"`{metric}` 的实测值不是数值"
                         f"（{pair[0]}={ra[metric]!r} / {pair[1]}={rb[metric]!r}），无法判定")
            v.hypotheses.append(hv)
            continue
        if math.isnan(a) or math.isnan(b) or math.isinf(a) or math.isinf(b):
            hv.verdict = "INCONCLUSIVE"
            hv.reason = (f"`{metric}` 实测值出现非有限数 NaN/Inf 发散"
                         f"（{pair[0]}={a} / {pair[1]}={b}），数值格式或求解器已失稳发散")
            hv.recommended_action = "检查 CFL 条件、时间步长 dt 或刚性系数设置，排除数值发散。"
            v.hypotheses.append(hv)
            continue
        # 假设常写成 |x| < |y|，但指标给的是带符号的值。
        # 不显式取绝对值就会拿 +0.05 和 -0.03 比大小 —— 结论直接反掉。
        # 预注册可用 "abs": true 显式声明；声明了但语句里没有 | 也照取绝对值。
        use_abs = bool(h.get("abs")) or ("|" in (h.get("statement", "")
                                              + h.get("falsification", "")))
        ca, cb = (abs(a), abs(b)) if use_abs else (a, b)
        hv.observed = (f"{metric}: {pair[0]}={a:.6g} vs {pair[1]}={b:.6g}")
        if use_abs:
            hv.observed += f"　（按绝对值比较：{ca:.6g} vs {cb:.6g}）"
        ok = _cmp(ca, cb, h.get("expected", ""))

        floor_confound = ""
        floor_ratio = None
        missing_guards = []
        for req in (h.get("support_required") or []):
            if req == "res_floor":
                ratios, problem = _resolution_ratios(
                    metric, meta.get("metric_units", {}), (ra, rb), (a, b), shared_floor,
                )
                if problem:
                    missing_guards.append(problem)
                    continue
                floor_ratio = max((ratio for ratio in ratios if ratio is not None), default=None)
                if floor_ratio is not None and floor_ratio <= 1.5:
                    floor_confound = (f"有正 res_floor 的求解器误差均在各自下限的 1.5 倍以内"
                                      f"（最大比值 {floor_ratio:.2f}）")
                elif use_abs and ratios[0] is not None and ratios[0] <= 1.5:
                    floor_confound = (f"`{pair[0]}` 的误差在自身 res_floor 的 1.5 倍以内"
                                      f"（比值 {ratios[0]:.2f}）")
            elif req == "identity_baseline" and not _identity_ready(grouped, metric):
                missing_guards.append(
                    "identity_baseline（恒等基线缺失、重复、运行失败，"
                    "或当前指标不是有限数值）")
            elif req == "noise_model" and not noise_declared:
                missing_guards.append(
                    "noise_model（结果未声明噪声模型，结论无法判断可迁移性）")

        if floor_confound:
            hv.verdict = "INCONCLUSIVE"
            hv.confound = floor_confound
            hv.reason = (f"预注册方向{'成立' if ok else '不成立'}，但结论被分辨率下限支配："
                         f"{hv.confound}。当前实验**无法区分**「方法更差」与「设置不足」。")
            hv.recommended_action = (
                "1) 论文里如实报告负结果 + 报告 res_floor；"
                "2) 补一个点密度更高（使 res_floor 远小于待比较误差）的实验再判定；"
                "3) 不要因为这一条就把方法优势改写成「精度略逊但保体积更好」——"
                "那是换个指标说同一件事，属于事后改判。")
        elif missing_guards:
            # 早先版本只查 res_floor 的量级，不查「要求的对照根本不在场」——
            # 跳过 prereg --results 直接核验时，缺对照的结果照样能拿 SUPPORTED。
            # 缺对照不判 SUPPORTED 也不判 REFUTED：无法排除混淆就是 INCONCLUSIVE。
            hv.verdict = "INCONCLUSIVE"
            hv.confound = "；".join(missing_guards)
            hv.reason = (f"预注册方向{'成立' if ok else '不成立'}，"
                         f"但假设要求的必要对照缺失，无法排除混淆：{hv.confound}。")
            hv.recommended_action = ("补齐缺失对照（恒等基线 / res_floor / 噪声模型声明）"
                                     "后重新核验；不要在缺对照时下方法优劣的结论。")
        elif ok:
            hv.verdict = "SUPPORTED"
            hv.reason = "预注册方向成立，且无已知混淆因素解释"
            if floor_ratio is not None:
                hv.reason += f"；误差与各自 res_floor 的最大比值为 {floor_ratio:.1f}"
            hv.recommended_action = "保留为支持性证据；同时报告效应量，别只报方向"
        else:
            hv.verdict = "REFUTED"
            hv.reason = "预注册方向不成立，且无已知混淆因素可解释"
            if floor_ratio is not None:
                hv.reason += f"；误差与各自 res_floor 的最大比值为 {floor_ratio:.1f}"
            hv.recommended_action = ("**如实写入论文的负结果。** "
                                     "先检查实现是否有缺陷（对照缺陷库 D-REP-*），"
                                     "确认无误后再下结论；不要改指标或换基线。")
        v.hypotheses.append(hv)

    if not v.hypotheses:
        v.notes.append("预注册里没有任何假设，等于没有验证计划")
    if v.supported and v.refuted:
        v.notes.append("出现**部分支持、部分推翻**的混合结果——这是常态，"
                       "论文里要分别陈述，不要只报支持的那几条。")
    if v.status == "ok" and not v.supported and not v.refuted and not v.inconclusive:
        v.notes.append("没有任何假设得到判定：检查结果数据是否完整")
    return v


def _one_row(grouped: dict[str, list[dict]], name: str) -> tuple[dict | None, str | None]:
    group = grouped.get(name.lower()) or []
    if not group:
        return None, None
    if len(group) > 1:
        return None, "duplicate"
    return group[0], None


def _missing_evidence(pair: tuple[str, str], metric: str,
                      ra: dict | None, rb: dict | None,
                      ra_problem: str | None = None,
                      rb_problem: str | None = None) -> str:
    """缺指标、重复求解器或运行失败都不是否定证据。失败原因必须留在判定说明里。"""
    parts = []
    for name, row, problem in ((pair[0], ra, ra_problem), (pair[1], rb, rb_problem)):
        if problem == "duplicate":
            parts.append(f"求解器 `{name}` 重复出现，无法确定用哪一行")
            continue
        if row is None:
            parts.append(f"没有求解器 `{name}`")
            continue
        if _failed(row):
            parts.append(f"`{name}` 运行失败：{row.get('error')}")
            continue
        if metric in row:
            continue
        parts.append(f"`{name}` 缺少指标 `{metric}`")
    return "无法判定（缺结果不是否定证据）：" + "；".join(parts)


def _reject_unknown_schema(res: Any) -> None:
    if not isinstance(res, dict) or "schema" not in res:
        return
    schema = res.get("schema")
    if schema in ACCEPTED_RESULT_SCHEMAS:
        return
    raise ResultSchemaError(
        f"不兼容的结果 schema {schema!r}；接受 {sorted(ACCEPTED_RESULT_SCHEMAS)}。"
        "未进行核验，不会给出 SUPPORTED。"
    )


def _frozen_config_problem(prereg: dict[str, Any], result: Any) -> str | None:
    """v2 结果必须回报冻结字段，旧文件仍允许缺少追溯字段。"""
    if not isinstance(result, dict):
        return None
    declared = prereg.get("reproduce")
    actual = result.get("config")
    is_v2 = result.get("schema") == "pfdenoise.fieldmate.results/2"
    if isinstance(declared, dict):
        for key in ("shape", "n", "noise", "seed", "solvers", "dense_mult", "solver_kwargs"):
            if key not in declared:
                continue
            if not isinstance(actual, dict) or key not in actual:
                if is_v2:
                    return f"结果缺少冻结条件 `{key}`"
                continue
            want, got = declared[key], actual[key]
            if type(want) is not type(got) or want != got:
                return f"冻结条件 `{key}` 不一致：预注册 {want!r}，结果 {got!r}"

    matrix = prereg.get("matrix")
    if not isinstance(matrix, dict):
        if "matrix" in prereg and is_v2:
            return "预注册矩阵必须是对象"
        return None
    if is_v2:
        required = ("shape", "n", "solvers", "noises", "seeds")
        missing = [key for key in required if key not in matrix]
        if missing:
            return f"预注册矩阵缺少冻结条件 {missing}"
    for key in ("protocol", "shape", "n", "solvers", "dense_mult", "solver_kwargs"):
        if key not in matrix:
            continue
        if not isinstance(actual, dict) or key not in actual:
            if is_v2:
                return f"矩阵结果缺少冻结条件 `{key}`"
            continue
        if type(actual[key]) is not type(matrix[key]) or actual[key] != matrix[key]:
            return f"矩阵冻结条件 `{key}` 不一致"
    for key, collection in (("noise", "noises"), ("seed", "seeds")):
        if collection not in matrix:
            continue
        allowed = matrix[collection]
        if not isinstance(allowed, list) or not allowed:
            return f"预注册矩阵 `{collection}` 无效"
        if not isinstance(actual, dict) or key not in actual:
            if is_v2:
                return f"矩阵结果缺少冻结条件 `{key}`"
            continue
        got = actual[key]
        if not any(type(got) is type(value) and got == value for value in allowed):
            return f"矩阵条件 `{key}` 未注册"
    if isinstance(actual, dict) and "noise" in actual and "seed" in actual:
        parent = prereg.get("id")
        result_id = result.get("experiment_id")
        expected = f"{parent}/{actual['noise']}/seed-{actual['seed']}"
        allowed_ids = (expected,) if is_v2 else (None, parent, expected)
        if result_id not in allowed_ids:
            return "矩阵单元编号与结果条件不一致"
    return None


def verify_file(prereg_path: str | Path, results_path: str | Path,
                meta: dict[str, Any] | None = None, *, strict: bool = False) -> Verdict:
    raw = Path(prereg_path).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    d = json.loads(raw.decode("utf-8"))
    res = json.loads(Path(results_path).read_text(encoding="utf-8"))
    _reject_unknown_schema(res)
    rows = res["rows"] if isinstance(res, dict) and "rows" in res else res
    m = dict(meta or {})
    if isinstance(res, dict):
        for k in ("res_floor", "noise", "created", "solver", "solvers", "metric_units"):
            if k in res:
                m.setdefault(k, res[k])
        if "counterexamples" in res:
            m.setdefault("counterexamples", res["counterexamples"])
    if "created" not in m:
        m["created"] = _mtime_iso(results_path)
        m["created_source"] = "file_mtime"
    else:
        m.setdefault("created_source", "result")
    problem = experiment_binding_problem(
        d.get("id"), res.get("experiment_id") if isinstance(res, dict) else None)
    if problem is None:
        problem = _frozen_config_problem(d, res)
    declared = _declared_prereg_sha(res)
    if problem:
        m["binding"] = "mismatch"
        m["binding_problem"] = problem
    elif declared is None:
        if strict:
            raise BindingError(
                "严格模式要求结果声明预注册 SHA-256（prereg.sha256 或 prereg_sha256）。"
                "未进行科学判定。")
        m["binding"] = "unverified"
    elif _norm_sha256(declared) != digest:
        m["binding"] = "mismatch"
        m["binding_problem"] = "预注册文件 SHA-256 与结果声明不一致"
    else:
        m["binding"] = "matched"
    return verify(d, rows, m)


def _mtime_iso(p: str | Path) -> str:
    from datetime import datetime, timezone
    ts = os.path.getmtime(str(p))
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _md(s: str) -> str:
    """markdown 表格单元格转义。

    假设文本里到处是 `|radius_drift(x)|` 这种竖线，**不转义会把整张表冲散**。
    这不是洁癖：数学记号里的绝对值符号在表格里是真会出事的。
    """
    return str(s).replace("|", "\\|").replace("\n", " ")


def verify_markdown(v: Verdict, d: dict[str, Any]) -> str:
    L = ["## 结果核验（对照预注册）\n"]
    L.append(f"> 预注册 `{v.prereg_id}`　注册于 `{v.created}`\n")
    if v.backfilled:
        L.append("> ⚠ **事后补注册**——记录中的结果时间早于预注册。"
                 "这只是来源信息，不是外部可信时间证明。\n")
    if v.binding == "mismatch" or v.status == "binding_mismatch":
        L.append("> **未出具科学判定**：预注册绑定失败。\n")
    elif v.binding == "unverified":
        L.append("> 预注册摘要未声明，绑定状态为 unverified。下面的判定不是内容绑定证明。\n")
    elif v.status == "config_error":
        L.append("> 存在配置错误。配置错误不是假设被推翻。\n")
    L.append(f"**主张**：{_md(d.get('claim', ''))}\n")
    L.append(f"**结论**：✅ 支持 {len(v.supported)} 条　"
             f"❌ 推翻 {len(v.refuted)} 条　"
             f"⚠ 无法判定 {len(v.inconclusive)} 条\n")
    L.append("| # | 假设 | 判定 | 实测 | 说明 |")
    L.append("|---|---|---|---|---|")
    icon = {"SUPPORTED": "✅ SUPPORTED", "REFUTED": "❌ REFUTED",
            "INCONCLUSIVE": "⚠ INCONCLUSIVE", "UNTESTED": "· UNTESTED",
            "CONFIG_ERROR": "⛔ CONFIG_ERROR"}
    for h in v.hypotheses:
        L.append("| {} | {} | {} | {} | {} |".format(
            _md(h.id), _md(h.statement), icon.get(h.verdict, h.verdict),
            _md(h.observed or "-"), _md(h.reason or "-")))
    L.append("\n### 下一步该做什么\n")
    for h in v.hypotheses:
        if h.recommended_action:
            L.append(f"- **{h.id}**（{icon.get(h.verdict, h.verdict)}）：{h.recommended_action}")
    if v.notes:
        L.append("\n### 核验器附加提醒\n")
        for n in v.notes:
            L.append(f"- {n}")
    L.append("\n---\n")
    L.append("**负结果也要写进论文。** 预注册的价值不在于让结果好看，"
             "而在于让别人能复核「你为什么相信（或不相信）这个结论」。")
    return "\n".join(L)
