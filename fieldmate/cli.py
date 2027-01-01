"""统一 CLI —— 面向任意 Agent Harness 的无状态命令入口。

退出码：0 成功 / 1 校验失败 / 2 数据源失败 / 3 参数错误（coverage 下为语料未覆盖）
       4 gaps 无 STRONG 级候选 / 5 verify 或 reflect 有假设被推翻
"""

from __future__ import annotations

import argparse
import sys

from .services import (
    EXIT_ARGS,
    EXIT_NO_COVERAGE,
    EXIT_NO_STRONG,
    EXIT_OK,
    EXIT_REFUTED,
    EXIT_SOURCE,
    EXIT_VALIDATION,
    collect_read_sources,
    install_skill,
    list_assets_text,
    run_compare,
    run_coverage,
    run_diagnose,
    run_evaluate,
    run_gaps,
    run_harvest,
    run_patterns,
    run_prereg,
    run_read,
    run_reflect,
    run_sources,
    run_topics,
    run_verify,
)

_collect_read_sources = collect_read_sources
__all__ = [
    "EXIT_ARGS", "EXIT_NO_COVERAGE", "EXIT_NO_STRONG", "EXIT_OK",
    "EXIT_REFUTED", "EXIT_SOURCE", "EXIT_VALIDATION", "main",
]
_MJ = {"choices": ["markdown", "json"], "default": "markdown"}
_PURPOSE = {"choices": ["implement", "beat", "cite", "build-on"], "default": "beat"}
_HOSTS = ["agents", "antigravity", "claude", "codex", "cursor", "zcode"]


def _run_list(_args) -> int:
    print(list_assets_text())
    return EXIT_OK


def _run_doctor(args) -> int:
    from .doctor import run as doctor_run
    return doctor_run(include_net=args.net, as_json=args.json)


def _add(sp: argparse.ArgumentParser, *specs: tuple[str, dict]) -> argparse.ArgumentParser:
    for flag, kw in specs:
        sp.add_argument(flag, **kw)
    return sp


def _build_parser() -> argparse.ArgumentParser:
    from . import __version__
    p = argparse.ArgumentParser(
        prog="fieldmate", description="fieldmate：计算科学文献比对、缺陷规则与实验核验工具")
    p.add_argument("--version", action="version", version=f"fieldmate {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    _add(sub.add_parser("harvest", help="自动语料构建"),
         ("--per-query", {"type": int, "default": 10, "dest": "per_query"}),
         ("--only", {"default": "high", "choices": ["high", "all"]}),
         ("--no-term-gate", {"action": "store_true"}),
         ("--no-download", {"action": "store_true"}),
         ("--llm-cmd", {"dest": "llm_cmd", "default": None}),
         ("--interval", {"type": float, "default": 3.0}),
         ("--out", {"default": None}), ("--format", _MJ)).set_defaults(func=run_harvest)
    sub.add_parser("list", help="列出缺陷库与规则覆盖").set_defaults(func=_run_list)

    for name, text, fn, fmts in (
        ("compare", "检索 + 匹配 + 出横向对比表", run_compare, ["markdown", "json", "csv"]),
        ("gaps", "挖掘精进点（含证据强度分级）", run_gaps, ["markdown", "json"]),
    ):
        sp = _add(sub.add_parser(name, help=text),
                  ("--query", {}), ("--query-file", {"dest": "query_file"}),
                  ("--path", {"nargs": "*", "default": None}),
                  ("--corpus", {"default": None}), ("--limit", {"type": int, "default": 30}),
                  ("--interval", {"type": float, "default": 3.0}),
                  ("--format", {"choices": fmts, "default": "markdown"}),
                  ("--out", {"default": None}), ("--library", {"default": None}),
                  ("--rules", {"default": None}), ("--fulltext", {"action": "store_true"}),
                  ("--cache", {"default": None}))
        if name == "compare":
            sp.add_argument("--dry-run", action="store_true")
        else:
            _add(sp, ("--min-rate", {"type": float, "default": 0.5}),
                 ("--min-n", {"type": int, "default": 5}))
        sp.set_defaults(func=fn)

    _add(sub.add_parser("read", help="五槽抽取与渐进披露阅读卡"),
         ("--path", {"nargs": "*", "default": None}), ("--purpose", _PURPOSE),
         ("--l2", {"action": "store_true"}),
         ("--per-slot", {"type": int, "default": 4, "dest": "per_slot"}),
         ("--refine-assumptions", {"action": "store_true"}),
         ("--llm-cmd", {"dest": "llm_cmd", "default": None}),
         ("--format", _MJ)).set_defaults(func=run_read)

    _add(sub.add_parser("prereg", help="实验预注册：新建模板或校验"),
         ("--init", {"action": "store_true"}), ("--id", {"default": None}),
         ("--prereg", {"default": None}), ("--results", {"default": None}),
         ("--format", _MJ), ("--out", {"default": None})).set_defaults(func=run_prereg)

    for name, text, fn in (
        ("verify", "结果核验：对照预注册给出三态判定", run_verify),
        ("reflect", "实验负结果反思与参数建议", run_reflect),
    ):
        sp = _add(sub.add_parser(name, help=text),
                  ("--prereg", {"required": True}), ("--results", {"required": True}),
                  ("--format", _MJ), ("--out", {"default": None}))
        if name == "verify":
            sp.add_argument("--strict", action="store_true")
        sp.set_defaults(func=fn)

    _add(sub.add_parser("diagnose", help="论文槽位提取与缺陷模式对拍"),
         ("--path", {"required": True}), ("--purpose", _PURPOSE),
         ("--library", {"default": None}), ("--rules", {"default": None}),
         ("--format", _MJ), ("--out", {"default": None})).set_defaults(func=run_diagnose)
    _add(sub.add_parser("evaluate", help="用 gold set 评估检测规则"),
         ("--gold", {"default": None}), ("--cache", {"default": None}),
         ("--format", _MJ), ("--strict", {"action": "store_true"})).set_defaults(func=run_evaluate)
    _add(sub.add_parser("patterns", help="查看缺陷库与检测规则覆盖"),
         ("--library", {"default": None}), ("--rules", {"default": None}),
         ("--json", {"action": "store_true"})).set_defaults(func=run_patterns)

    for name, text, fn in (("coverage", "语料覆盖审计", run_coverage),
                           ("topics", "主题空间审计", run_topics)):
        sp = _add(sub.add_parser(name, help=text),
                  ("--corpus", {"default": None}), ("--cache", {"default": None}),
                  ("--out", {"default": None}))
        sp.add_argument("--format", **_MJ) if name == "coverage" else sp.add_argument(
            "--show", type=int, default=4)
        sp.set_defaults(func=fn)

    _add(sub.add_parser("doctor", help="环境体检（默认离线；--net 探测 arXiv）"),
         ("--net", {"action": "store_true"}),
         ("--json", {"action": "store_true"})).set_defaults(func=_run_doctor)
    _add(sub.add_parser("sources", help="体检数据源（arXiv / 本地 PDF）"),
         ("--query", {"default": None}), ("--query-file", {"dest": "query_file", "default": None}),
         ("--path", {"nargs": "*", "default": None}),
         ("--limit", {"type": int, "default": 5})).set_defaults(func=run_sources)
    _add(sub.add_parser("install-skill", help="挂载 fieldmate skill 到宿主工作区"),
         ("--workspace", {"default": "."}),
         ("--host", {"choices": _HOSTS, "default": "zcode"}),
         ("--global", {"dest": "is_global", "action": "store_true"}),
         ).set_defaults(func=install_skill)
    return p


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    args = _build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
