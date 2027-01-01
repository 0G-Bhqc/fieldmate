"""文献对比、语料审计、缺陷匹配与阅读卡服务。"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

EXIT_OK, EXIT_VALIDATION, EXIT_SOURCE, EXIT_ARGS, EXIT_NO_STRONG, EXIT_REFUTED = 0, 1, 2, 3, 4, 5
EXIT_NO_COVERAGE = 3


def resolve_query(query: str | None = None, query_file: str | None = None) -> str:
    """按 --query > --query-file > FIELDMATE_QUERY 解析检索式。"""
    if query:
        return query
    if query_file:
        return Path(query_file).read_text(encoding="utf-8").strip()
    return (os.environ.get("FIELDMATE_QUERY") or "").strip()


def _err_json(msg: str) -> str:
    return json.dumps({"ok": False, "error": msg}, ensure_ascii=False)


def _run_read_refine(extracted: list, llm_cmd: str) -> dict[str, dict]:
    from fieldmate.extract.refine import refine_assumptions
    from fieldmate.llm import LLMError
    refined: dict[str, dict] = {}
    for pid, text, _ in extracted:
        try:
            refined[pid] = refine_assumptions(text, llm_cmd)
        except LLMError as e:
            print(f"[refine] {pid}：{e}", file=sys.stderr)
            refined[pid] = {"error": str(e), "candidates": [], "dropped": []}
    return refined


def _write_out(path: str | None, content: str) -> None:
    if path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        print(f"[out] {p}", file=sys.stderr)


def _maybe_fulltext(papers: list, use_ft: bool, cache: str | None, desc: str) -> dict | None:
    if not use_ft:
        if not any(p.fulltext for p in papers):
            print("[hint] 未抓全文（--fulltext）；仅摘要下证据强度为 WEAK。", file=sys.stderr)
        return None
    from fieldmate.sources.fulltext import attach_fulltext, corpus_fingerprint, default_cache
    st = attach_fulltext(papers, cache=Path(cache) if cache else default_cache(), verbose=True)
    fp = corpus_fingerprint(papers)
    print(f"[fulltext] 下载={st['downloaded']} 缓存={st['cached']} 解析={st['parsed']} "
          f"失败={st['failed']} fp={fp}", file=sys.stderr)
    return {"stat": st, "fingerprint": fp, "query": desc}


def _collect_papers(query: str, paths: list[str] | None, corpus: str | None,
                    limit: int, interval: float, cache: str | None) -> tuple[list, str, str | None]:
    from fieldmate.sources.arxiv import RateLimiter, collect
    from fieldmate.sources.fulltext import load_manifest
    from fieldmate.sources.local import load_paths
    papers, source = [], "mixed"
    try:
        if query:
            papers += collect(query, target=limit, limiter=RateLimiter(interval))
            source = "arxiv"
        if paths:
            papers += load_paths(paths)
        if corpus:
            bulk, cst = load_manifest(corpus, cache=cache, verbose=True)
            papers += bulk
            source = "corpus" if source == "mixed" else f"{source}+corpus"
            if not cst["n_fulltext"] and not query and not paths:
                print("[warn] 该 manifest 无可用全文，结果仅作线索。", file=sys.stderr)
                source = "local"
    except Exception as e:
        return [], source, str(e)
    return papers, source, None


def _build_rows(papers: list, library_path: str | None = None,
                rules_path: str | None = None) -> tuple[list, dict, list]:
    from fieldmate.compare.matrix import build_matrix, defect_stats
    from fieldmate.match.patterns import load_library, load_rules, match_all
    lib, rules = load_library(library_path), load_rules(rules_path)
    rows = build_matrix(papers, match_all(papers, lib, rules))
    return rows, defect_stats(rows, lib), lib


def _render_matrix(rows: list, stats: dict, lib: list, query: str, src: str, fmt: str) -> str:
    from fieldmate.compare.matrix import matrix_csv, matrix_json, matrix_markdown
    if fmt == "json":
        return matrix_json(rows, stats, query, src)
    return matrix_csv(rows) if fmt == "csv" else matrix_markdown(rows, stats, query, src, lib)


def compare_papers_text(query: str | None = None, paths: list[str] | None = None,
                        limit: int = 20, fmt: str = "markdown",
                        library_path: str | None = None, rules_path: str | None = None) -> str:
    from fieldmate.sources.arxiv import collect
    from fieldmate.sources.local import load_paths
    papers = (collect(query, target=limit) if query else []) + (load_paths(paths) if paths else [])
    if not papers:
        return _err_json("没有取到论文；检查 query / paths / limit")
    rows, stats, lib = _build_rows(papers, library_path, rules_path)
    return _render_matrix(rows, stats, lib, query or "", "mixed", fmt)


def run_compare(args) -> int:
    from fieldmate.compare.matrix import matrix_json
    q = resolve_query(args.query, getattr(args, "query_file", None))
    desc = q or (f"local:{args.path}" if args.path else "")
    papers, src, err = _collect_papers(
        q, args.path, args.corpus, args.limit, args.interval, args.cache)
    if err or not papers:
        print(f"[{'source' if err else 'validate'}] {err or '没有取到任何论文'}", file=sys.stderr)
        return EXIT_SOURCE if err else EXIT_VALIDATION
    if args.dry_run:
        print(json.dumps({"query": desc, "source": src, "retrieved": len(papers),
                          "papers": [p.to_dict() for p in papers]}, ensure_ascii=False, indent=2))
        return EXIT_OK
    _maybe_fulltext(papers, bool(args.fulltext), args.cache, desc)
    rows, stats, lib = _build_rows(papers, args.library, args.rules)
    print(_render_matrix(rows, stats, lib, desc, src, args.format),
          end="" if args.format == "csv" else "\n")
    _write_out(args.out, matrix_json(rows, stats, desc, src))
    return EXIT_OK


def list_assets_text() -> str:
    from fieldmate.eval.prf import load_goldset
    from fieldmate.match.patterns import load_library, load_rules
    lib, rules, gold = load_library(), load_rules(), load_goldset()
    rids = {r["id"] for r in rules.get("rules", [])}
    n_t = sum(1 for g in gold if g.get("corpus") == "target")
    lines = [f"缺陷库 {len(lib)} 条  规则 {len(rids)} 条  gold {len(gold)} 条（目标 {n_t} 条）\n"]
    lines.extend(f"  [{'✔' if d['id'] in rids else '✖'}] {d['id']:<12} {d.get('class', '?'):<15} "
                 f"sev={d.get('severity', '?'):<7} {d['title'][:50]}" for d in lib)
    if miss := [d["id"] for d in lib if d["id"] not in rids]:
        lines.append(f"\n以下缺陷无可执行检测规则：{miss}")
    lines.append("\n语料来源：libraries/corpus.json / arXiv 检索（CS/ML 为主）")
    return "\n".join(lines)


def collect_read_sources(corpus: dict, extra_paths: list[str]) -> list[tuple[str, str]]:
    """按解析后的真实路径去重，语料语义 id 优先于 --path 文件名。"""
    from fieldmate.eval.prf import _resolve_paper_path
    src, seen = [], set()
    items = list((corpus.get("papers") or {}).items()) + [(Path(p).stem, p) for p in extra_paths]
    for pid, path in items:
        r = _resolve_paper_path(path)
        if (k := str(r.resolve())) not in seen:
            seen.add(k)
            src.append((pid, str(r)))
    return src


def _extract_cards(src: list[tuple[str, str]], per_slot: int, l2: bool) -> tuple[list, list]:
    from fieldmate.extract.disclose import reading_card_l1, reading_card_l2
    from fieldmate.extract.slots import extract_slots
    from fieldmate.sources.arxiv import Paper
    from fieldmate.sources.local import parse_pdf
    cards, slots_list = [], []
    for pid, path in src:
        text, _ = parse_pdf(Path(path))
        if not text:
            print(f"[skip] {pid}：无法解析 {path}", file=sys.stderr)
            continue
        ps = extract_slots(Paper(id=pid, title=Path(path).stem, abstract=""),
                           text, per_slot=per_slot)
        c1 = reading_card_l1(ps)
        if l2:
            c1.update(reading_card_l2(ps))
        cards.append(c1)
        slots_list.append((pid, text, ps))
    return cards, slots_list


def read_cards_text(paths: list[str], purpose: str = "beat", l2: bool = False,
                    per_slot: int = 4, fmt: str = "markdown") -> str:
    from fieldmate.extract.disclose import card_markdown
    cards, _ = _extract_cards([(Path(p).stem, p) for p in paths], per_slot, l2)
    if not cards:
        return _err_json('没有可解析的 PDF；检查路径或安装 ".[pdf]"')
    if fmt == "json":
        return json.dumps({"ok": True, "cards": cards}, ensure_ascii=False, indent=2)
    return card_markdown(cards, purpose=purpose, l2=l2)


def run_read(args) -> int:
    from fieldmate.eval.prf import load_corpus
    from fieldmate.extract.disclose import card_markdown
    from fieldmate.extract.slots import cross_assumptions
    if args.refine_assumptions and not args.llm_cmd:
        print("[validate] --refine-assumptions 需要 --llm-cmd", file=sys.stderr)
        return EXIT_ARGS
    cards, extracted = _extract_cards(
        collect_read_sources(load_corpus(), args.path or []), args.per_slot, args.l2)
    if not cards:
        print("[validate] 没有可用的全文", file=sys.stderr)
        return EXIT_SOURCE
    refined = _run_read_refine(extracted, args.llm_cmd) if args.refine_assumptions else {}
    shared = cross_assumptions([ps for _, _, ps in extracted])
    if args.format == "json":
        payload: dict[str, Any] = {"cards": cards}
        if shared:
            payload["shared_assumptions"] = shared
        if refined:
            payload["refined_assumptions"] = refined
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return EXIT_OK
    print(card_markdown(cards, purpose=args.purpose, l2=args.l2))
    if shared:
        print("\n## 跨论文共同假设（粗筛，需人工确认）\n")
        print("\n".join(f"- {s['shared_by']} 篇共享：{s['papers']}" for s in shared))
    return EXIT_OK


def _compute_gaps(papers: list, q: str, min_rate: float, min_n: int,
                  lib_p: str | None = None, rules_p: str | None = None) -> tuple[list, str, str]:
    from fieldmate.gaps.mine import gaps_json, gaps_markdown, mine_gaps
    rows, stats, lib = _build_rows(papers, lib_p, rules_p)
    gaps = mine_gaps(rows, stats, lib, min_rate=min_rate, min_n=min_n)
    return gaps, gaps_markdown(gaps, q, len(rows)), gaps_json(gaps, q, len(rows))


def gaps_text(corpus: str | None, paths: list[str] | None = None, query: str | None = None,
              limit: int = 20, min_rate: float = 0.5, min_n: int = 5, fmt: str = "markdown") -> str:
    papers, _, err = _collect_papers(query or "", paths, corpus, limit, 3.0, None)
    if err or not papers:
        return _err_json(err or "没有取到论文；检查 corpus / paths / query")
    _, md, out_json = _compute_gaps(papers, query or "", min_rate, min_n)
    return out_json if fmt == "json" else md


def run_gaps(args) -> int:
    q = resolve_query(args.query, getattr(args, "query_file", None))
    papers, _, err = _collect_papers(
        q, args.path, args.corpus, args.limit, args.interval, args.cache)
    if err or not papers:
        print(f"[{'source' if err else 'validate'}] {err or '没有取到论文'}", file=sys.stderr)
        return EXIT_SOURCE if err else EXIT_VALIDATION
    ft = _maybe_fulltext(papers, bool(args.fulltext), args.cache, q)
    gaps, md, out_json = _compute_gaps(
        papers, q, args.min_rate, args.min_n, args.library, args.rules)
    if ft:
        md = md.replace("## 精进点候选\n", f"## 精进点候选\n\n> 语料指纹 `{ft['fingerprint']}`\n")
    print(md if args.format == "markdown" else out_json)
    _write_out(args.out, out_json)
    return EXIT_OK if any(g.strength == "STRONG" for g in gaps) else EXIT_NO_STRONG


def _load_manifest_safe(corpus: str, cache: str | None = None) -> tuple[list | None, str]:
    from fieldmate.sources.fulltext import load_manifest
    try:
        return load_manifest(corpus, cache=cache, verbose=True)[0], ""
    except FileNotFoundError as e:
        return None, _err_json(str(e))


def audit_topics_text(corpus: str, cache: str | None = None,
                      show: int = 3) -> tuple[int, str, dict | None]:
    from fieldmate.audit.topics import audit_topics, report_markdown
    papers, err = _load_manifest_safe(corpus, cache)
    if papers is None:
        return EXIT_SOURCE, err, None
    au = audit_topics(papers)
    return EXIT_OK, report_markdown(au, show=show), au.to_dict()


def audit_coverage_text(corpus: str, cache: str | None = None,
                        fmt: str = "markdown") -> tuple[int, str, dict | None]:
    from fieldmate.audit.coverage import audit_coverage, report_markdown
    papers, err = _load_manifest_safe(corpus, cache)
    if papers is None:
        return EXIT_SOURCE, err, None
    rep = audit_coverage(papers)
    data = rep.to_dict()
    text = json.dumps(data, ensure_ascii=False, indent=2) if fmt == "json" else report_markdown(rep)
    return (EXIT_OK if not rep.by_verdict("NO_COVERAGE") else EXIT_NO_COVERAGE), text, data


def _audit_out(args, fn, *fn_args) -> int:
    if not args.corpus:
        print("请用 --corpus 指定检索 manifest", file=sys.stderr)
        return EXIT_VALIDATION
    code, text, data = fn(*fn_args)
    print(text if data is not None else f"[source] {text}",
          file=sys.stdout if data is not None else sys.stderr)
    if data is not None:
        _write_out(args.out, json.dumps(data, ensure_ascii=False, indent=2))
    return code


def run_topics(args) -> int:
    return _audit_out(args, audit_topics_text, args.corpus, args.cache, args.show)


def run_coverage(args) -> int:
    return _audit_out(args, audit_coverage_text, args.corpus, args.cache, args.format)


def patterns_payload(lib_p: str | None = None,
                     rules_p: str | None = None) -> tuple[list, dict, dict]:
    from fieldmate.match.patterns import load_library, load_rules
    lib, rules = load_library(lib_p), load_rules(rules_p)
    rids, lids = {r["id"] for r in rules.get("rules", [])}, {d["id"] for d in lib}
    rt = {d["id"] for d in lib if d.get("detect_by") == "runtime"}
    return lib, rules, {
        "n_defects": len(lib), "n_rules": len(rids),
        "missing_rules": sorted(lids - rids - rt),
        "runtime_only": sorted(lids & rt), "orphan_rules": sorted(rids - lids),
    }


def patterns_json_text(lib_p: str | None = None, rules_p: str | None = None) -> str:
    lib, rules, s = patterns_payload(lib_p, rules_p)
    rids = {r["id"] for r in rules.get("rules", [])}
    items = [{"id": d["id"], "title": d["title"], "class": d.get("class"),
              "severity": d.get("severity"), "status": d.get("status"),
              "has_executable_rule": d["id"] in rids, "detection": d.get("detection")} for d in lib]
    return json.dumps({"n_defects": s["n_defects"], "n_rules": s["n_rules"], "defects": items,
                       "missing_rules": s["missing_rules"], "orphan_rules": s["orphan_rules"]},
                      ensure_ascii=False, indent=2)


def run_patterns(args) -> int:
    lib, rules, s = patterns_payload(args.library, args.rules)
    if args.json:
        print(json.dumps({"library": lib, "rules": rules, **s}, ensure_ascii=False, indent=2))
        return EXIT_OK
    rids, rt = {r["id"] for r in rules.get("rules", [])}, set(s["runtime_only"])
    print(f"缺陷库：{s['n_defects']} 条；检测规则：{s['n_rules']} 条\n")
    for d in lib:
        tag = "✔" if d["id"] in rids else ("— 运行时缺陷" if d["id"] in rt else "✖ 无规则")
        print(f"[{d['id']}] {d['title']}  {tag}\n"
              f"      class={d.get('class')} severity={d.get('severity')} status={d.get('status')}")
    if s["missing_rules"]:
        print(f"\n无可执行检测规则：{s['missing_rules']}")
    if s["runtime_only"]:
        print(f"\n运行时缺陷 {len(s['runtime_only'])} 条：{', '.join(s['runtime_only'])}")
    return EXIT_OK
