"""实验预注册、结果核验、反思、评估、数据源、诊断与 Skill 安装服务。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from .literature import (
    EXIT_ARGS,
    EXIT_NO_STRONG,
    EXIT_OK,
    EXIT_REFUTED,
    EXIT_SOURCE,
    EXIT_VALIDATION,
    _err_json,
    _write_out,
    resolve_query,
)


def run_harvest(args) -> int:
    from fieldmate.sources.corpus import harvest, harvest_markdown
    m = harvest(per_query=args.per_query, only=args.only, require_term=not args.no_term_gate,
                do_download=not args.no_download, interval=args.interval, out=args.out,
                verbose=True, llm_cmd=args.llm_cmd)
    out = (json.dumps(m, ensure_ascii=False, indent=2) if args.format == "json"
           else "\n" + harvest_markdown(m))
    print(out)
    return EXIT_OK if m["counts"]["accepted"] else EXIT_NO_STRONG


def load_results(path: str | Path) -> dict[str, Any]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        return {"rows": data}
    out = dict(data)
    if "rows" not in out and isinstance(data.get("matrix"), list):
        out["rows"] = data["matrix"]
    return out


def prereg_init_json(exp_id: str = "exp-001", out: str | None = None) -> str:
    from fieldmate.exp.prereg import new_template, save
    doc = new_template(exp_id)
    if out:
        save(doc, out)
        doc["written_to"] = out
    return json.dumps(doc, ensure_ascii=False, indent=2)


def run_prereg(args) -> int:
    from fieldmate.exp.prereg import new_template, prereg_markdown, save, validate
    if args.init:
        doc = new_template(args.id or "exp-001")
        if args.out:
            save(doc, args.out)
            print(f"[out] {args.out}", file=sys.stderr)
        print(json.dumps(doc, ensure_ascii=False, indent=2))
        return EXIT_OK
    if not args.prereg:
        print("[validate] 需要 --prereg <文件>，或用 --init 生成模板", file=sys.stderr)
        return EXIT_ARGS
    doc = json.loads(Path(args.prereg).read_text(encoding="utf-8"))
    problems = validate(doc, load_results(args.results) if args.results else None)
    print(json.dumps({"ok": not problems, "problems": problems}, ensure_ascii=False, indent=2)
          if args.format == "json" else prereg_markdown(doc, problems))
    return EXIT_OK if not problems else EXIT_VALIDATION


def run_verify(args) -> int:
    from fieldmate.exp.verify import BindingError, ResultSchemaError, verify_file, verify_markdown
    if not args.prereg or not args.results:
        print("[validate] 需要 --prereg 与 --results", file=sys.stderr)
        return EXIT_ARGS
    try:
        verdict = verify_file(args.prereg, args.results, strict=bool(args.strict))
    except (ResultSchemaError, BindingError) as exc:
        print(f"[validate] {exc}", file=sys.stderr)
        return EXIT_VALIDATION
    doc = json.loads(Path(args.prereg).read_text(encoding="utf-8"))
    out_json = json.dumps(verdict.to_dict(), ensure_ascii=False, indent=2)
    print(out_json if args.format == "json" else verify_markdown(verdict, doc))
    _write_out(args.out, out_json)
    if verdict.status in ("config_error", "binding_mismatch"):
        return EXIT_VALIDATION
    return EXIT_REFUTED if verdict.refuted else EXIT_OK


def verify_result_json(prereg: str, results: str) -> str:
    from fieldmate.exp.prereg import validate
    from fieldmate.exp.verify import verify
    p, r = Path(prereg), Path(results)
    for f, label in ((p, "prereg"), (r, "results")):
        if not f.exists():
            return _err_json(f"{label} 文件不存在：{f}")
    try:
        pd = json.loads(p.read_text(encoding="utf-8"))
        rd = json.loads(r.read_text(encoding="utf-8"))
    except Exception as e:
        return _err_json(f"JSON 解析失败：{e}")
    out = verify(pd, rd.get("rows", []), {"res_floor": rd.get("res_floor")}).to_dict()
    out["ok"] = True
    out["prereg_problems"] = validate(pd)
    return json.dumps(out, ensure_ascii=False, indent=2)


def reflect_text(prereg_path: str, results_path: str, fmt: str = "markdown") -> str:
    from fieldmate.exp.reflect import reflect_on_results, reflection_markdown
    try:
        diag = reflect_on_results(prereg_path, results_path)
    except Exception as e:
        return _err_json(f"反思分析失败：{e}")
    if fmt == "json":
        return json.dumps({"ok": True, "reflection": diag.to_dict()}, ensure_ascii=False, indent=2)
    return reflection_markdown(diag)


def run_reflect(args) -> int:
    from fieldmate.exp.reflect import reflect_on_results, reflection_markdown
    if not args.prereg or not args.results:
        print("[validate] 必须同时指定 --prereg 与 --results", file=sys.stderr)
        return EXIT_ARGS
    try:
        diag = reflect_on_results(args.prereg, args.results)
    except FileNotFoundError as e:
        print(f"[source] {e}", file=sys.stderr)
        return EXIT_SOURCE
    except Exception as e:
        print(f"[reflect] 反思分析失败：{e}", file=sys.stderr)
        return EXIT_VALIDATION
    out_json = json.dumps(diag.to_dict(), ensure_ascii=False, indent=2)
    md = reflection_markdown(diag)
    print(out_json if args.format == "json" else md)
    if args.out:
        _write_out(args.out, out_json if Path(args.out).suffix == ".json" else md)
    return EXIT_REFUTED if diag.refuted_count > 0 else EXIT_OK


def diagnose_text(path: str, purpose: str = "beat", fmt: str = "markdown") -> str:
    from fieldmate.research.diagnose import diagnose_paper, dossier_markdown
    try:
        dossier = diagnose_paper(path, purpose=purpose)
    except Exception as e:
        return _err_json(f"体检失败：{e}")
    if fmt == "json":
        return json.dumps({"ok": True, "dossier": dossier.to_dict()}, ensure_ascii=False, indent=2)
    return dossier_markdown(dossier)


def run_diagnose(args) -> int:
    from fieldmate.research.diagnose import diagnose_paper, dossier_markdown
    if not args.path:
        print("[validate] 请指定 --path <paper.pdf>", file=sys.stderr)
        return EXIT_ARGS
    try:
        dossier = diagnose_paper(args.path, purpose=args.purpose,
                                 library_path=args.library, rules_path=args.rules)
    except Exception as e:
        print(f"[diagnose] 体检失败：{e}", file=sys.stderr)
        return EXIT_SOURCE
    out_json = json.dumps(dossier.to_dict(), ensure_ascii=False, indent=2)
    md = dossier_markdown(dossier)
    print(out_json if args.format == "json" else md)
    if args.out:
        _write_out(args.out, out_json if Path(args.out).suffix == ".json" else md)
    return EXIT_OK


def _failure_notes(gold: list[dict], texts: dict[str, str]) -> list[str]:
    from fieldmate.compare.matrix import REPORT_ITEMS, re_search
    pats = {n: p for n, p, _ in REPORT_ITEMS}
    return [f"`{g['item']}` 在 {g['paper']} 上假阳性：{g.get('evidence', '')[:120]}"
            for g in gold if int(g["label"]) == 0 and (t := texts.get(g["paper"], ""))
            and re_search(pats.get(g["item"], "$^"), t)]


def evaluate_text(gold: str | None = None, cache: str | None = None,
                  fmt: str = "markdown") -> tuple[str, list[str]]:
    from fieldmate.eval.prf import (
        _load_texts,
        evaluate_items,
        load_corpus,
        load_goldset,
        prf_json,
        prf_markdown,
    )
    from fieldmate.sources.fulltext import default_cache
    goldset, corpus = load_goldset(gold), load_corpus()
    c_dir = Path(cache) if cache else Path(corpus.get("cache_dir") or default_cache())
    texts = _load_texts(c_dir, corpus)
    missing = sorted(p for p in {g["paper"] for g in goldset} if not texts.get(p))
    prf = evaluate_items(goldset, texts)
    n_ok = sum(r.tp + r.fp + r.fn + r.tn for r in prf)
    body = (prf_json(prf, n_ok) if fmt == "json"
            else prf_markdown(prf, n_ok, _failure_notes(goldset, texts)))
    return body, missing


def run_evaluate(args) -> int:
    body, missing = evaluate_text(args.gold, args.cache, args.format)
    if missing:
        print(f"[warn] gold set 引用的 {len(missing)} 篇没有全文：{missing}", file=sys.stderr)
        if args.strict:
            return EXIT_SOURCE
    print(body)
    return EXIT_OK


def sources_json_text(query: str | None = None, paths: list[str] | None = None,
                      limit: int = 3) -> str:
    from fieldmate.sources.arxiv import collect
    from fieldmate.sources.local import load_paths
    if not query and not paths:
        return _err_json("请至少指定一个数据源：query（arXiv 检索式）或 paths（本地 PDF 列表）")
    out: dict[str, Any] = {}
    if query:
        try:
            ps = collect(query, target=limit)
            out["arxiv"] = {"ok": True, "retrieved": len(ps), "titles": [p.title for p in ps]}
        except Exception as e:
            out["arxiv"] = {"ok": False, "error": str(e)}
    if paths:
        try:
            ps = load_paths(paths)
            out["local"] = {"ok": True, "parsed": len(ps),
                            "without_fulltext": sum(1 for p in ps if not p.fulltext),
                            "titles": [p.title[:80] for p in ps]}
        except Exception as e:
            out["local"] = {"ok": False, "error": str(e)}
    return json.dumps(out, ensure_ascii=False, indent=2)


def run_sources(args) -> int:
    query = resolve_query(args.query, getattr(args, "query_file", None))
    if not query and not args.path:
        print("请至少指定一个数据源：--query / --query-file 或 --path", file=sys.stderr)
        return EXIT_VALIDATION
    payload = json.loads(sources_json_text(query or None, args.path, args.limit))
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    ok = bool(payload) and all(v.get("ok") for v in payload.values() if isinstance(v, dict))
    return EXIT_OK if ok else EXIT_SOURCE


def install_skill(args) -> int:
    script = Path(__file__).resolve().parents[2] / "scripts" / "install_skill.py"
    if not script.exists():
        print(f"[install] 找不到安装脚本：{script}", file=sys.stderr)
        return EXIT_VALIDATION
    cmd = [sys.executable, str(script), "--workspace", args.workspace, "--host", args.host]
    if getattr(args, "is_global", False):
        cmd.append("--global")
    return subprocess.run(cmd).returncode
