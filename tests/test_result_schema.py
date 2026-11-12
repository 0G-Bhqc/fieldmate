"""pfdenoise 结果契约：坏 schema 不得判支持；缺指标和失败保持无法判定。"""

import json
from pathlib import Path

import pytest

from fieldmate.exp.verify import ResultSchemaError, verify_file

PREREG = {
    "id": "exp-schema",
    "created": "2026-11-02T10:00:00Z",
    "claim": "schema contract",
    "hypotheses": [
        {
            "id": "H1",
            "statement": "chamfer(laplacian) < chamfer(none)",
            "metric": "chamfer",
            "compare": "laplacian vs none",
            "expected": "pf_smaller",
            "falsification": "若 chamfer(laplacian) >= chamfer(none)，H1 被推翻",
            "support_required": ["identity_baseline", "noise_model"],
        },
        {
            "id": "H2",
            "statement": "chamfer(pf_ac_conserved) < chamfer(none)",
            "metric": "chamfer",
            "compare": "pf_ac_conserved vs none",
            "expected": "pf_smaller",
            "falsification": "若不成立则 H2 被推翻",
            "support_required": ["res_floor", "identity_baseline", "noise_model"],
        },
    ],
    "confounds": ["resolution"],
}


def _write(tmp_path: Path, name: str, payload: dict) -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _results(**extra):
    doc = {
        "schema": "pfdenoise.fieldmate.results/1",
        "created": "2026-11-02T11:00:00Z",
        "noise": "gaussian (zero mean)",
        "res_floor": 0.2,
        "rows": [
            {"solver": "none", "chamfer": 0.28},
            {"solver": "laplacian", "chamfer": 0.10},
            {"solver": "pf_ac_conserved", "chamfer": 0.22},
        ],
    }
    doc.update(extra)
    return doc


def test_known_schema_can_support_and_stay_inconclusive(tmp_path: Path):
    prereg = _write(tmp_path, "prereg.json", PREREG)
    results = _write(tmp_path, "results.json", _results())
    verdict = verify_file(prereg, results)
    by_id = {h.id: h.verdict for h in verdict.hypotheses}
    assert by_id["H1"] == "SUPPORTED"
    # 0.22 与 0.28 的较大值只有 res_floor=0.2 的 1.4 倍，方向成立也不能判支持。
    assert by_id["H2"] == "INCONCLUSIVE"


def test_missing_metric_is_untested_not_supported(tmp_path: Path):
    prereg = _write(tmp_path, "prereg.json", PREREG)
    doc = _results()
    del doc["rows"][1]["chamfer"]
    results = _write(tmp_path, "results.json", doc)
    verdict = verify_file(prereg, results)
    h1 = verdict.hypotheses[0]
    assert h1.verdict == "UNTESTED"
    assert "缺少指标" in h1.reason
    assert "SUPPORTED" not in h1.verdict


def test_solver_failure_is_kept_and_not_supported(tmp_path: Path):
    prereg = _write(tmp_path, "prereg.json", PREREG)
    doc = _results()
    doc["rows"][1] = {"solver": "laplacian", "error": "RuntimeError: boom"}
    results = _write(tmp_path, "results.json", doc)
    verdict = verify_file(prereg, results)
    h1 = verdict.hypotheses[0]
    assert h1.verdict == "UNTESTED"
    assert "RuntimeError: boom" in h1.reason


def test_unknown_schema_raises_before_any_verdict(tmp_path: Path):
    prereg = _write(tmp_path, "prereg.json", PREREG)
    results = _write(tmp_path, "results.json", _results(schema="nope/9"))
    with pytest.raises(ResultSchemaError, match="不会给出 SUPPORTED"):
        verify_file(prereg, results)


def test_legacy_results_without_schema_still_verify(tmp_path: Path):
    prereg = _write(tmp_path, "prereg.json", PREREG)
    doc = _results()
    del doc["schema"]
    results = _write(tmp_path, "results.json", doc)
    verdict = verify_file(prereg, results)
    assert verdict.hypotheses[0].verdict == "SUPPORTED"


def test_schema_v2_uses_the_same_verdicts(tmp_path: Path):
    prereg = _write(tmp_path, "prereg.json", PREREG)
    results = _write(tmp_path, "results.json", _results(schema="pfdenoise.fieldmate.results/2"))
    verdict = verify_file(prereg, results)
    assert verdict.hypotheses[0].verdict == "SUPPORTED"
    assert verdict.hypotheses[1].verdict == "INCONCLUSIVE"


@pytest.mark.parametrize(
    ("row_floor", "expected"), [(0.02, "SUPPORTED"), (0.2, "INCONCLUSIVE")]
)
def test_resolution_uses_the_compared_solvers(tmp_path: Path, row_floor, expected):
    prereg = _write(tmp_path, "prereg.json", PREREG)
    doc = _results(
        res_floor=None, metric_units={"chamfer": "length", "res_floor": "length_half_voxel"},
    )
    doc["rows"][0]["res_floor"] = 0.25
    doc["rows"][1]["res_floor"] = 0.5
    doc["rows"][2]["res_floor"] = row_floor
    results = _write(tmp_path, "results.json", doc)

    assert verify_file(prereg, results).hypotheses[1].verdict == expected


def test_unrelated_floor_cannot_supply_the_required_control(tmp_path: Path):
    prereg = _write(tmp_path, "prereg.json", PREREG)
    doc = _results(res_floor=0.02)
    doc["rows"][1]["res_floor"] = 0.02
    results = _write(tmp_path, "results.json", doc)

    h2 = verify_file(prereg, results).hypotheses[1]
    assert h2.verdict == "INCONCLUSIVE"
    assert "当前比较" in h2.confound


@pytest.mark.parametrize("floor", [-1, True, "invalid", float("nan"), float("inf"), 10**400])
def test_invalid_floor_does_not_satisfy_the_control(tmp_path: Path, floor):
    prereg = _write(tmp_path, "prereg.json", PREREG)
    doc = _results(res_floor=0.0)
    doc["rows"][2]["res_floor"] = floor
    results = _write(tmp_path, "results.json", doc)

    h2 = verify_file(prereg, results).hypotheses[1]
    assert h2.verdict == "INCONCLUSIVE"
    assert "有限非负数" in h2.confound


@pytest.mark.parametrize(
    "metric_units", [{"chamfer": "percent"}, {"chamfer": "length", "res_floor": "degree"}]
)
def test_resolution_requires_compatible_units(tmp_path: Path, metric_units):
    prereg = _write(tmp_path, "prereg.json", PREREG)
    results = _write(tmp_path, "results.json", _results(res_floor=0.02, metric_units=metric_units))

    h2 = verify_file(prereg, results).hypotheses[1]
    assert h2.verdict == "INCONCLUSIVE"
    assert "单位" in h2.confound
