"""README、可安装模块与 MCP 注册清单之间的发布契约。"""

from __future__ import annotations

import sys
import types
from pathlib import Path

from fieldmate.mcp import server

ROOT = Path(__file__).resolve().parents[1]
MCP_MODULE = "fieldmate.mcp.server"


def test_readme_documents_the_installable_module_entry_point():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"python -m {MCP_MODULE}" in readme
    assert f'"args": ["-m", "{MCP_MODULE}"]' in readme
    assert "fieldmate.adapters.mcp.server" not in readme
    assert "adapters/mcp/server.py" not in readme


def test_readme_lists_the_actual_tool_names():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for name in server.TOOL_NAMES:
        assert f"`{name}`" in readme, f"README 漏了实际 MCP 工具 {name}"
    for stale_name in (
        "compare_literature",
        "query_corpus_topics",
        "check_corpus_coverage",
        "list_defect_patterns",
        "read_paper_card",
        "init_preregistration",
        "inspect_preregistration",
        "verify_experiment",
        "system_doctor",
    ):
        assert f"`{stale_name}`" not in readme, f"README 仍使用旧工具名 {stale_name}"


def test_declared_tool_names_match_runtime_registration(monkeypatch):
    """用最小 FastMCP 替身执行真实 _serve，核对实际注册名而非只测常量。"""
    registered: list[str] = []
    runs: list[str] = []

    class FakeFastMCP:
        def __init__(self, name: str):
            runs.append(name)

        def tool(self):
            def register(fn):
                registered.append(fn.__name__)
                return fn
            return register

        def run(self):
            runs.append("run")

    mcp = types.ModuleType("mcp")
    mcp_server = types.ModuleType("mcp.server")
    fastmcp = types.ModuleType("mcp.server.fastmcp")
    fastmcp.FastMCP = FakeFastMCP
    monkeypatch.setitem(sys.modules, "mcp", mcp)
    monkeypatch.setitem(sys.modules, "mcp.server", mcp_server)
    monkeypatch.setitem(sys.modules, "mcp.server.fastmcp", fastmcp)

    assert server._serve() == 0
    assert tuple(registered) == server.TOOL_NAMES
    assert len(registered) == len(set(registered)) == 12
    assert runs == ["fieldmate", "run"]
