#!/usr/bin/env python
"""wheel 冒烟测试：构建 wheel、干净 venv 安装，并在无关 cwd 校验 CLI 与 MCP 入口。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import venv
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "build" / "wheelhouse"
EXPECTED_TOOL_NAMES = (
    "compare_papers", "read_card", "mine_gaps", "verify_result", "prereg_init",
    "audit_coverage", "audit_topics", "evaluate_rules", "list_patterns", "check_sources",
    "diagnose_paper_tool", "reflect_on_experiment",
)


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", **kw)
    if r.returncode != 0:
        tail = (r.stdout + r.stderr)[-1500:]
        cmd_s = " ".join(map(str, cmd))
        raise SystemExit(f"[smoke] 命令失败（exit {r.returncode}）：{cmd_s}\n{tail}")
    return r


def main() -> int:
    print("[smoke] 1/5 构建 wheel …")
    DIST.mkdir(parents=True, exist_ok=True)
    run([sys.executable, "-m", "pip", "wheel", ".", "--no-deps",
         "--wheel-dir", str(DIST)], cwd=str(ROOT))
    wheels = sorted(DIST.glob("fieldmate-*.whl"))
    assert wheels, "没有产出 fieldmate wheel"
    whl = wheels[-1]
    print(f"[smoke]    {whl.name}")

    with tempfile.TemporaryDirectory(prefix="fm-smoke-") as td:
        td = Path(td)
        print("[smoke] 2/5 干净 venv 安装（非 editable）…")
        venv.create(td / "venv", with_pip=True)
        py = td / "venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
        run([str(py), "-m", "pip", "install", "--quiet", str(whl)])

        workdir = td / "work"
        workdir.mkdir()

        def fm(*args: str, expect: int) -> str:
            r = subprocess.run([str(py), "-m", "fieldmate", *args],
                               capture_output=True, text=True,
                               encoding="utf-8", errors="replace", cwd=str(workdir))
            if r.returncode != expect:
                raise SystemExit(
                    f"[smoke] fieldmate {' '.join(args)} 退出码 {r.returncode}，预期 {expect}\n"
                    f"{(r.stdout + r.stderr)[-1500:]}"
                )
            return r.stdout

        print("[smoke] 3/5 核心子命令（无关 cwd）…")
        list_out = fm("list", expect=0)
        assert "缺陷库" in list_out, "list 未输出缺陷库统计"
        fm("patterns", "--json", expect=0)
        fm("doctor", expect=0)
        print("[smoke]    list / patterns / doctor ✓")

        print("[smoke] 4/5 prereg 初始化与校验 + 包内资源装载 …")
        prereg = workdir / "smoke-exp.json"
        fm("prereg", "--init", "--out", str(prereg), expect=0)
        assert prereg.exists(), "prereg --init 未产出文件"
        fm("prereg", "--prereg", str(prereg), expect=0)

        check_script = workdir / "check_pkg_data.py"
        check_script.write_text(
            "from importlib import resources\n"
            "import sys\n"
            "target = sys.argv[1]\n"
            "p = resources.files('fieldmate').joinpath(*target.split('/'))\n"
            "print(p)\n"
            "sys.exit(0 if p.is_file() else 1)\n",
            encoding="utf-8",
        )
        loc = run([str(py), str(check_script), "libraries/corpus_bulk.json"], cwd=str(workdir))
        manifest = loc.stdout.strip()
        assert Path(manifest).is_file(), "包内 corpus_bulk.json 缺失"
        loc2 = run([str(py), str(check_script), "prompts/assumption_refine.md"], cwd=str(workdir))
        assert Path(loc2.stdout.strip()).is_file(), "包内 prompts 缺失"

        cov = subprocess.run([str(py), "-m", "fieldmate", "coverage", "--corpus", manifest],
                             capture_output=True, text=True,
                             encoding="utf-8", errors="replace", cwd=str(workdir))
        if cov.returncode not in (0, 3):
            raise SystemExit(
                f"[smoke] coverage 退出码 {cov.returncode}（预期 0/3）\n"
                f"{(cov.stdout + cov.stderr)[-1500:]}"
            )
        assert "篇有全文" in cov.stdout, "coverage 未输出统计"
        print(f"[smoke]    coverage --corpus ✓（退出码 {cov.returncode}）")

        print("[smoke] 5/5 MCP 模块入口与 12 个工具注册清单 …")
        fake_root = workdir / "fake_mcp_sdk"
        fake_pkg = fake_root / "mcp" / "server"
        fake_pkg.mkdir(parents=True)
        (fake_root / "mcp" / "__init__.py").write_text("", encoding="utf-8")
        (fake_pkg / "__init__.py").write_text("", encoding="utf-8")
        (fake_pkg / "fastmcp.py").write_text(
            "import json\n"
            "class FastMCP:\n"
            "    def __init__(self, name): self.name = name; self.tools = []\n"
            "    def tool(self):\n"
            "        def register(fn):\n"
            "            self.tools.append(fn.__name__)\n"
            "            return fn\n"
            "        return register\n"
            "    def run(self): print(json.dumps(self.tools))\n",
            encoding="utf-8",
        )
        env = {**os.environ, "PYTHONPATH": str(fake_root)}
        mcp_run = subprocess.run(
            [str(py), "-m", "fieldmate.mcp.server"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            cwd=str(workdir), env=env,
        )
        if mcp_run.returncode != 0:
            raise SystemExit(
                f"[smoke] MCP 入口退出码 {mcp_run.returncode}\n"
                f"{(mcp_run.stdout + mcp_run.stderr)[-1500:]}"
            )
        tool_names = tuple(json.loads(mcp_run.stdout))
        assert tool_names == EXPECTED_TOOL_NAMES, f"MCP 注册工具清单不一致：{tool_names!r}"
        print(f"[smoke]    python -m fieldmate.mcp.server ✓（{len(tool_names)} 个工具）")

    print("[smoke] ✓ 全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
