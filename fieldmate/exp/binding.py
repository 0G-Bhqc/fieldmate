"""预注册与结果文件的 SHA-256 绑定及冻结条件校验。"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

__all__ = [
    "ACCEPTED_RESULT_SCHEMAS",
    "BindingError",
    "ResultSchemaError",
    "declared_prereg_sha",
    "experiment_binding_problem",
    "frozen_config_problem",
    "norm_sha256",
    "prereg_digest",
    "reject_unknown_schema",
    "resolve_file_binding",
]

# 单元格编号格式：<父实验 id>/<条件>/seed-<整数>
_CELL_TAIL = re.compile(r"^[A-Za-z0-9_]+/seed-[0-9]+$")
_DEFAULT_SWEEP_KEYS = (("noises", "noise"), ("seeds", "seed"))

# 缺省 schema 的旧结果仍允许核验；一旦声明就必须是以下版本之一。
ACCEPTED_RESULT_SCHEMAS = frozenset({
    "fieldmate.results/1",
    "fieldmate.results/2",
})


class ResultSchemaError(ValueError):
    """结果声明了当前核验器不认识的 schema。"""


class BindingError(ValueError):
    """严格模式下结果缺少预注册 SHA-256 摘要。"""


def norm_sha256(value: str) -> str:
    text = value.strip().lower()
    if text.startswith("sha256:"):
        text = text[7:]
    return text


def prereg_digest(prereg_path: str | Path) -> tuple[bytes, str]:
    raw = Path(prereg_path).read_bytes()
    return raw, hashlib.sha256(raw).hexdigest()


def declared_prereg_sha(res: Any) -> str | None:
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
    """父实验 id 与 `<父实验>/<条件>/seed-<N>` 合法，其余均拒收。"""
    if not experiment_id:
        return None
    parent = str(prereg_id or "").strip()
    child = str(experiment_id).strip()
    if not parent:
        return "结果声明了 experiment_id，但预注册没有 id"
    if child == parent:
        return None
    prefix = parent + "/"
    if child.startswith(prefix) and _CELL_TAIL.fullmatch(child[len(prefix):]):
        return None
    return f"experiment_id `{child}` 不属于预注册 `{parent}` 的参数网格单元"


def reject_unknown_schema(res: Any) -> None:
    if not isinstance(res, dict) or "schema" not in res:
        return
    schema = res.get("schema")
    if schema in ACCEPTED_RESULT_SCHEMAS:
        return
    raise ResultSchemaError(
        f"不兼容的结果 schema {schema!r}；接受 {sorted(ACCEPTED_RESULT_SCHEMAS)}。"
        "未进行核验，不会给出 SUPPORTED。"
    )


def _exact_equal(a: Any, b: Any) -> bool:
    """类型严格相等（防止 bool 与 int 互相等价）。"""
    return type(a) is type(b) and a == b


def _identify_sweep_keys(grid: dict[str, Any], actual: Any) -> dict[str, str]:
    """识别参数网格中的扫描集合键 -> 单值结果键映射。"""
    sweeps: dict[str, str] = {}
    for collection, singular in _DEFAULT_SWEEP_KEYS:
        if collection in grid:
            sweeps[collection] = singular
    if isinstance(actual, dict):
        for key, value in grid.items():
            if (key in sweeps or not isinstance(value, list)
                    or not key.endswith("s") or len(key) < 2):
                continue
            singular = key[:-1]
            if key not in actual and singular in actual:
                sweeps[key] = singular
    return sweeps


def _check_reproduce(declared: Any, actual: Any, is_v2: bool) -> str | None:
    if not isinstance(declared, dict):
        return None
    for key, want in declared.items():
        if not isinstance(actual, dict) or key not in actual:
            if is_v2:
                return f"结果缺少冻结条件 `{key}`"
            continue
        if not _exact_equal(want, actual[key]):
            return f"冻结条件 `{key}` 不一致：预注册 {want!r}，结果 {actual[key]!r}"
    return None


def _check_grid(grid: dict[str, Any], prereg_id: Any, result: dict[str, Any],
                actual: Any, is_v2: bool) -> str | None:
    sweeps = _identify_sweep_keys(grid, actual)
    if is_v2 and not sweeps:
        return "预注册参数网格缺少扫描条件"

    for key, want in grid.items():
        if key in sweeps:
            continue
        if not isinstance(actual, dict) or key not in actual:
            if is_v2:
                return f"参数网格结果缺少冻结条件 `{key}`"
            continue
        if not _exact_equal(actual[key], want):
            return f"参数网格冻结条件 `{key}` 不一致"

    for collection, singular in sweeps.items():
        allowed = grid[collection]
        if not isinstance(allowed, list) or not allowed:
            return f"预注册参数网格 `{collection}` 无效"
        if not isinstance(actual, dict) or singular not in actual:
            if is_v2:
                return f"参数网格结果缺少冻结条件 `{singular}`"
            continue
        got = actual[singular]
        if not any(_exact_equal(got, item) for item in allowed):
            return f"参数网格条件 `{singular}` 未注册"

    if isinstance(actual, dict) and "noise" in actual and "seed" in actual:
        expected = f"{prereg_id}/{actual['noise']}/seed-{actual['seed']}"
        allowed_ids = (expected,) if is_v2 else (None, prereg_id, expected)
        if result.get("experiment_id") not in allowed_ids:
            return "参数网格单元编号与结果条件不一致"
    return None


def frozen_config_problem(prereg: dict[str, Any], result: Any) -> str | None:
    """比较 prereg.reproduce 的全部声明键及 prereg.matrix 扫描条件。"""
    if not isinstance(result, dict):
        return None
    actual = result.get("config")
    is_v2 = result.get("schema") == "fieldmate.results/2"

    err = _check_reproduce(prereg.get("reproduce"), actual, is_v2)
    if err:
        return err

    grid = prereg.get("matrix")
    if not isinstance(grid, dict):
        if "matrix" in prereg and is_v2:
            return "预注册参数网格必须是对象"
        return None
    return _check_grid(grid, prereg.get("id"), result, actual, is_v2)


def resolve_file_binding(
    prereg: dict[str, Any],
    result: Any,
    digest: str,
    *,
    strict: bool = False,
) -> tuple[str, str | None]:
    """返回 (binding_status, problem_message)。"""
    problem = experiment_binding_problem(
        prereg.get("id"),
        result.get("experiment_id") if isinstance(result, dict) else None,
    )
    if problem is None:
        problem = frozen_config_problem(prereg, result)
    declared = declared_prereg_sha(result)
    if problem:
        return "mismatch", problem
    if declared is None:
        if strict:
            raise BindingError(
                "严格模式要求结果声明预注册 SHA-256（prereg.sha256 或 prereg_sha256）。"
                "未进行科学判定。"
            )
        return "unverified", None
    if norm_sha256(declared) != digest:
        return "mismatch", "预注册文件 SHA-256 与结果声明不一致"
    return "matched", None
