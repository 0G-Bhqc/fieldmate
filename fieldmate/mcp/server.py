"""MCP server —— 挂进任何支持 MCP 的宿主（stdio transport，12 个工具）。"""

from __future__ import annotations

import json
import sys

from fieldmate.services import (
    audit_coverage_text,
    audit_topics_text,
    compare_papers_text,
    diagnose_text,
    evaluate_text,
    gaps_text,
    patterns_json_text,
    prereg_init_json,
    read_cards_text,
    reflect_text,
    sources_json_text,
    verify_result_json,
)


def compare_papers(query: str | None = None, paths: list[str] | None = None,
                   limit: int = 20, fmt: str = "markdown",
                   library_path: str | None = None, rules_path: str | None = None) -> str:
    """横向对比一批论文（fmt: markdown | json | csv）。"""
    return compare_papers_text(query, paths, limit, fmt, library_path, rules_path)


def read_card(paths: list[str], purpose: str = "beat", l2: bool = False,
              per_slot: int = 4, fmt: str = "markdown") -> str:
    """五槽阅读卡：按阅读目的渐进披露候选句。"""
    return read_cards_text(paths, purpose, l2, per_slot, fmt)


def mine_gaps(corpus: str, paths: list[str] | None = None, query: str | None = None,
              limit: int = 20, min_rate: float = 0.5, min_n: int = 5,
              fmt: str = "markdown") -> str:
    """从横向对比挖精进点（每条带出处名单与关联缺陷）。"""
    return gaps_text(corpus, paths, query, limit, min_rate, min_n, fmt)


def verify_result(prereg: str, results: str) -> str:
    """对照预注册核验结果，给出 SUPPORTED / REFUTED / INCONCLUSIVE 三态判定。"""
    return verify_result_json(prereg, results)


def prereg_init(exp_id: str = "exp-001", out: str | None = None) -> str:
    """生成实验预注册模板 JSON。"""
    return prereg_init_json(exp_id, out)


def audit_coverage(corpus: str, fmt: str = "markdown") -> str:
    """语料覆盖审计（按命中出处分层）。"""
    _, text, _ = audit_coverage_text(corpus, fmt=fmt)
    return text


def audit_topics(corpus: str, show: int = 3) -> str:
    """主题空间审计（每条命中附原文片段）。"""
    _, text, _ = audit_topics_text(corpus, show=show)
    return text


def evaluate_rules(gold: str | None = None, cache: str | None = None,
                   fmt: str = "markdown") -> str:
    """用人工标注 gold set 评估检测规则精确率/召回率。"""
    body, missing = evaluate_text(gold, cache, fmt)
    head = (json.dumps({"missing_fulltext": missing}, ensure_ascii=False) + "\n") if missing else ""
    return head + body


def list_patterns(library_path: str | None = None, rules_path: str | None = None) -> str:
    """列出缺陷库并标注每条是否已有可执行检测规则。"""
    return patterns_json_text(library_path, rules_path)


def check_sources(query: str | None = None, paths: list[str] | None = None,
                  limit: int = 3) -> str:
    """体检数据源是否可用（arXiv / 本地 PDF）。"""
    return sources_json_text(query, paths, limit)


def diagnose_paper_tool(path: str, purpose: str = "beat", fmt: str = "markdown") -> str:
    """论文槽位提取与缺陷模式对拍。"""
    return diagnose_text(path, purpose, fmt)


def reflect_on_experiment(prereg_path: str, results_path: str, fmt: str = "markdown") -> str:
    """对核验被推翻或混淆的结果输出根因诊断与参数建议。"""
    return reflect_text(prereg_path, results_path, fmt)


TOOL_FUNCTIONS = (
    compare_papers, read_card, mine_gaps, verify_result, prereg_init,
    audit_coverage, audit_topics, evaluate_rules, list_patterns, check_sources,
    diagnose_paper_tool, reflect_on_experiment,
)
TOOL_NAMES = tuple(tool.__name__ for tool in TOOL_FUNCTIONS)


def _serve() -> int:
    try:
        from mcp.server.fastmcp import FastMCP
    except ImportError:
        print('需要 MCP SDK：pip install "fieldmate[mcp]"', file=sys.stderr)
        return 2
    srv = FastMCP("fieldmate")
    for tool in TOOL_FUNCTIONS:
        srv.tool()(tool)
    srv.run()
    return 0


if __name__ == "__main__":
    sys.exit(_serve())
