"""test_research.py — 文献诊断与实验反思单测。"""

from __future__ import annotations

import json
import subprocess
import sys

from fieldmate.exp.reflect import reflect_on_results, reflection_markdown
from fieldmate.research import DiagnosticDossier, diagnose_paper, dossier_markdown


def test_dossier_markdown_renders_slots_and_defects():
    dossier = DiagnosticDossier(
        paper_id="sample_paper",
        paper_path="sample_paper.pdf",
        reading_card={
            "protocol": {"title": "Protocol", "candidates": ["h = 1/64, dt = 1e-4"]},
            "claim": {"title": "Claim", "candidates": ["We propose a method."]},
        },
        matched_defects=[
            {"id": "D-RES-001", "category": "resolution", "severity": "HIGH", "title": "missing h"}
        ],
    )
    md = dossier_markdown(dossier)
    assert "sample_paper" in md
    assert "D-RES-001" in md
    assert "h = 1/64" in md
    assert dossier.to_dict()["paper_id"] == "sample_paper"


def test_diagnose_paper_missing_file_raises(tmp_path):
    missing = tmp_path / "nope.pdf"
    try:
        diagnose_paper(missing)
    except FileNotFoundError as exc:
        assert "nope.pdf" in str(exc)
    else:
        raise AssertionError("expected FileNotFoundError")


def test_reflect_on_refuted_results(tmp_path):
    prereg_data = {
        "id": "exp-test-reflect",
        "created": "2026-10-09T00:00:00Z",
        "claim": "测试体积漂移被推翻的反思",
        "hypotheses": [
            {
                "id": "H1",
                "statement": "|radius_drift(method_a)| < 0.01",
                "metric": "radius_drift",
                "expected": "smaller",
                "falsification": "若实测漂移大于等于 0.01 则被推翻",
                "compare": "method_a vs baseline_b",
                "abs": True,
            }
        ],
        "confounds": [],
        "backend": "",
        "status": "registered",
    }
    results_data = {
        "query": "test",
        "created": "2026-10-09T00:01:00Z",
        "rows": [
            {"solver": "method_a", "radius_drift": -0.15},
            {"solver": "baseline_b", "radius_drift": -0.005},
        ],
    }

    prereg_file = tmp_path / "prereg.json"
    results_file = tmp_path / "results.json"
    prereg_file.write_text(json.dumps(prereg_data), encoding="utf-8")
    results_file.write_text(json.dumps(results_data), encoding="utf-8")

    diag = reflect_on_results(prereg_file, results_file)
    assert diag.refuted_count == 1
    assert len(diag.gradients) == 1
    g = diag.gradients[0]
    assert g.metric == "radius_drift"
    assert "D-MOD-001" in g.related_defects
    assert g.suggested_solver == "pf_ac_conserved"

    md = reflection_markdown(diag)
    assert "实验负结果自愈与反向反思报告" in md
    assert "D-MOD-001" in md


def test_mcp_server_exposes_diagnose_and_reflect_without_removed_tools():
    from fieldmate.mcp import server as mod

    for tool_name in ("diagnose_paper_tool", "reflect_on_experiment"):
        assert callable(getattr(mod, tool_name))
        assert tool_name in mod.TOOL_NAMES

    for removed in ("discover_breakthroughs", "design_experiment"):
        assert not hasattr(mod, removed)
        assert removed not in mod.TOOL_NAMES


def test_cli_removed_breakthrough_and_design_subcommands():
    for cmd in ("breakthrough", "design"):
        r = subprocess.run(
            [sys.executable, "-m", "fieldmate", cmd, "--help"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
        )
        assert r.returncode != 0
