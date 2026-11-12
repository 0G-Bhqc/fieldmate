"""核验入口：失败行、未知比较符、布尔值、重复求解器和预注册绑定。"""

import json
from pathlib import Path

import pytest

from fieldmate.cli import EXIT_OK, EXIT_REFUTED, EXIT_VALIDATION, main
from fieldmate.exp.verify import BindingError, verify, verify_file


def _prereg(**extra):
    doc = {
        "id": "exp-pfdenoise-006",
        "created": "2026-01-01T00:00:00Z",
        "claim": "测试主张",
        "hypotheses": [{
            "id": "H1",
            "statement": "a 的 drift 小于 b",
            "metric": "drift",
            "compare": "a vs b",
            "expected": "pf_smaller",
            "falsification": "若不成立，H1 被推翻",
            "support_required": [],
        }],
        "confounds": ["分辨率"],
    }
    doc.update(extra)
    return doc


def _rows():
    return [{"solver": "a", "drift": 0.1}, {"solver": "b", "drift": 0.2}]


def test_error_with_metrics_is_untested_not_supported():
    rows = [{"solver": "a", "drift": 0.1, "error": "failed"},
            {"solver": "b", "drift": 0.2}]
    verdict = verify(_prereg(), rows, {})
    assert verdict.hypotheses[0].verdict == "UNTESTED"
    assert "failed" in verdict.hypotheses[0].reason
    assert verdict.supported == []


def test_array_expected_is_config_error_not_typeerror():
    doc = _prereg()
    doc["hypotheses"][0]["expected"] = ["pf_smaller"]
    verdict = verify(doc, _rows(), {})
    assert verdict.status == "config_error"
    assert verdict.hypotheses[0].verdict == "CONFIG_ERROR"
    assert verdict.refuted == []


def test_frozen_condition_mismatch_is_not_a_verdict(tmp_path: Path):
    prereg_doc = _prereg()
    prereg_doc["reproduce"] = {"shape": "sphere", "n": 20, "noise": "gaussian", "seed": 1,
                               "solvers": ["a", "b"]}
    prereg = _write(tmp_path, "prereg.json", prereg_doc)
    digest = __import__("hashlib").sha256(prereg.read_bytes()).hexdigest()
    results = _write(tmp_path, "results.json", {
        "created": "2026-01-02T00:00:00Z",
        "experiment_id": "exp-pfdenoise-006",
        "prereg_sha256": digest,
        "config": {"shape": "torus", "n": 20, "noise": "gaussian", "seed": 1,
                   "solvers": ["a", "b"]},
        "rows": _rows(),
    })
    verdict = verify_file(prereg, results, strict=True)
    assert verdict.status == "binding_mismatch"
    assert "shape" in verdict.notes[0]
    assert verdict.supported == []


def test_unknown_expected_is_config_error_not_refuted():
    doc = _prereg()
    doc["hypotheses"][0]["expected"] = "typo"
    verdict = verify(doc, _rows(), {})
    assert verdict.status == "config_error"
    assert verdict.hypotheses[0].verdict == "CONFIG_ERROR"
    assert verdict.refuted == []


def test_v2_cannot_omit_a_frozen_solver_parameter(tmp_path: Path):
    prereg = _write(tmp_path, "prereg.json", _prereg(reproduce={
        "solver_kwargs": {"a": {"strength": 0.5}},
    }))
    digest = __import__("hashlib").sha256(prereg.read_bytes()).hexdigest()
    results = _write(tmp_path, "results.json", {
        "schema": "pfdenoise.fieldmate.results/2",
        "prereg_sha256": digest,
        "config": {},
        "rows": _rows(),
    })
    verdict = verify_file(prereg, results, strict=True)
    assert verdict.status == "binding_mismatch"
    assert any("solver_kwargs" in note for note in verdict.notes)
    assert not verdict.supported


def test_matrix_results_bind_conditions_and_cell_identity(tmp_path: Path):
    matrix = {"protocol": "pfdenoise.main/1", "shape": "sphere", "n": 80,
              "solvers": ["a", "b"], "dense_mult": 4,
              "solver_kwargs": {"a": {"strength": 0.5}},
              "noises": ["gaussian", "gaussian_hi"], "seeds": [7, 11]}
    prereg = _write(tmp_path, "prereg.json", _prereg(matrix=matrix))
    digest = __import__("hashlib").sha256(prereg.read_bytes()).hexdigest()
    config = {"protocol": "pfdenoise.main/1", "shape": "sphere", "n": 80,
              "solvers": ["a", "b"],
              "dense_mult": 4, "solver_kwargs": {"a": {"strength": 0.5}},
              "noise": "gaussian", "seed": 7}
    doc = {"schema": "pfdenoise.fieldmate.results/2", "prereg_sha256": digest,
           "created": "2026-01-02T00:00:00Z",
           "experiment_id": "exp-pfdenoise-006/gaussian/seed-7",
           "config": config, "rows": _rows()}
    result = _write(tmp_path, "results.json", doc)
    assert verify_file(prereg, result, strict=True).binding == "matched"

    for key, bad in (("protocol", "legacy_oracle"), ("shape", "torus"),
                     ("n", 81), ("solvers", ["a"]),
                     ("dense_mult", 2), ("noise", "aniso"), ("seed", 9),
                     ("seed", True), ("solver_kwargs", {"a": {"strength": 1.0}})):
        changed = dict(config, **{key: bad})
        result = _write(tmp_path, "results.json", {**doc, "config": changed})
        verdict = verify_file(prereg, result, strict=True)
        assert verdict.status == "binding_mismatch", key
        assert not verdict.supported

    wrong_id = {**doc, "experiment_id": "exp-pfdenoise-006/gaussian/seed-11"}
    verdict = verify_file(prereg, _write(tmp_path, "results.json", wrong_id), strict=True)
    assert verdict.status == "binding_mismatch"
    missing = dict(config)
    del missing["seed"]
    verdict = verify_file(prereg, _write(tmp_path, "results.json", {**doc, "config": missing}),
                          strict=True)
    assert verdict.status == "binding_mismatch"
    incomplete = _write(tmp_path, "incomplete.json", _prereg(matrix={"shape": "sphere"}))
    bad_matrix = {**doc, "prereg_sha256": __import__("hashlib").sha256(
        incomplete.read_bytes()).hexdigest()}
    verdict = verify_file(incomplete, _write(tmp_path, "results.json", bad_matrix), strict=True)
    assert verdict.status == "binding_mismatch"

    legacy = {key: value for key, value in doc.items()
              if key not in ("schema", "config")}
    verdict = verify_file(prereg, _write(tmp_path, "results.json", legacy), strict=True)
    assert verdict.binding == "matched"
    legacy_parent = {**doc, "schema": "pfdenoise.fieldmate.results/1",
                     "experiment_id": "exp-pfdenoise-006"}
    verdict = verify_file(prereg, _write(tmp_path, "results.json", legacy_parent), strict=True)
    assert verdict.binding == "matched"


def test_bool_metric_is_not_a_number():
    rows = [{"solver": "a", "drift": True}, {"solver": "b", "drift": 0.2}]
    verdict = verify(_prereg(), rows, {})
    assert verdict.hypotheses[0].verdict == "UNTESTED"
    assert "不是数值" in verdict.hypotheses[0].reason


def test_duplicate_solver_is_untested():
    rows = [{"solver": "a", "drift": 0.1}, {"solver": "a", "drift": 9.0},
            {"solver": "b", "drift": 0.2}]
    verdict = verify(_prereg(), rows, {})
    assert verdict.hypotheses[0].verdict == "UNTESTED"
    assert "重复" in verdict.hypotheses[0].reason


def test_failed_identity_baseline_is_not_treated_as_present():
    doc = _prereg()
    doc["hypotheses"][0]["support_required"] = ["identity_baseline"]
    rows = _rows() + [{"solver": "none", "drift": 0.0, "error": "baseline failed"}]
    verdict = verify(doc, rows, {})
    assert verdict.hypotheses[0].verdict == "INCONCLUSIVE"
    assert verdict.supported == []


def test_nan_stays_inconclusive():
    rows = [{"solver": "a", "drift": float("nan")}, {"solver": "b", "drift": 0.2}]
    verdict = verify(_prereg(), rows, {})
    assert verdict.hypotheses[0].verdict == "INCONCLUSIVE"


def test_valid_direction_still_supported():
    verdict = verify(_prereg(), _rows(), {})
    assert verdict.hypotheses[0].verdict == "SUPPORTED"
    assert verdict.status == "ok"


def _write(tmp_path: Path, name: str, payload: dict) -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_matching_sha_and_child_experiment_are_accepted(tmp_path: Path):
    prereg = _write(tmp_path, "prereg.json", _prereg())
    digest = __import__("hashlib").sha256(prereg.read_bytes()).hexdigest()
    results = _write(tmp_path, "results.json", {
        "created": "2026-01-02T00:00:00Z",
        "experiment_id": "exp-pfdenoise-006/gaussian_hi/seed-11",
        "prereg": {"sha256": digest},
        "rows": _rows(),
    })
    verdict = verify_file(prereg, results)
    assert verdict.binding == "matched"
    assert verdict.hypotheses[0].verdict == "SUPPORTED"


def test_one_byte_change_rejects_scientific_verdict(tmp_path: Path):
    prereg = _write(tmp_path, "prereg.json", _prereg())
    digest = __import__("hashlib").sha256(prereg.read_bytes()).hexdigest()
    flipped = digest[:-1] + ("0" if digest[-1] != "0" else "1")
    results = _write(tmp_path, "results.json", {
        "created": "2026-01-02T00:00:00Z",
        "prereg_sha256": flipped,
        "rows": _rows(),
    })
    verdict = verify_file(prereg, results)
    assert verdict.status == "binding_mismatch"
    assert verdict.binding == "mismatch"
    assert verdict.supported == []
    assert verdict.refuted == []


def test_missing_sha_is_unverified_until_strict(tmp_path: Path):
    prereg = _write(tmp_path, "prereg.json", _prereg())
    results = _write(tmp_path, "results.json", {
        "created": "2026-01-02T00:00:00Z",
        "rows": _rows(),
    })
    verdict = verify_file(prereg, results)
    assert verdict.binding == "unverified"
    assert verdict.hypotheses[0].verdict == "SUPPORTED"
    with pytest.raises(BindingError):
        verify_file(prereg, results, strict=True)


def test_foreign_experiment_id_is_not_a_child(tmp_path: Path):
    prereg = _write(tmp_path, "prereg.json", _prereg())
    digest = __import__("hashlib").sha256(prereg.read_bytes()).hexdigest()
    results = _write(tmp_path, "results.json", {
        "created": "2026-01-02T00:00:00Z",
        "experiment_id": "exp-other/gaussian/seed-7",
        "prereg_sha256": digest,
        "rows": _rows(),
    })
    verdict = verify_file(prereg, results)
    assert verdict.status == "binding_mismatch"
    assert verdict.supported == []


def test_unparsed_time_does_not_invent_backfill():
    verdict = verify(_prereg(), _rows(), {"created": "昨天"})
    assert verdict.backfilled is False
    assert any("无法解析" in note for note in verdict.notes)


def test_cli_exit_codes(tmp_path: Path, capsys):
    prereg = _write(tmp_path, "prereg.json", _prereg())
    good = _write(tmp_path, "good.json", {"created": "2026-01-02T00:00:00Z", "rows": _rows()})
    assert main(["verify", "--prereg", str(prereg), "--results", str(good),
                 "--format", "json"]) == EXIT_OK
    capsys.readouterr()

    typo = _prereg()
    typo["hypotheses"][0]["expected"] = "typo"
    bad_pre = _write(tmp_path, "typo.json", typo)
    assert main(["verify", "--prereg", str(bad_pre), "--results", str(good),
                 "--format", "json"]) == EXIT_VALIDATION

    refuted_rows = [{"solver": "a", "drift": 0.4}, {"solver": "b", "drift": 0.2}]
    refuted = _write(tmp_path, "refuted.json", {
        "created": "2026-01-02T00:00:00Z", "rows": refuted_rows})
    assert main(["verify", "--prereg", str(prereg), "--results", str(refuted),
                 "--format", "json"]) == EXIT_REFUTED
