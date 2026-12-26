# FieldMate

**给计算研究 Agent 加上可执行的物理与数值护栏：先预注册可证伪主张，再按固定协议核验结果。**

FieldMate 是一个与宿主框架无关的计算研究 Copilot，面向相场、PDE 仿真与几何处理。它把文献比对、缺陷规则、实验预注册和结果核验放进同一条可审计工作流；核心规则使用 Python 标准库，不绑定任何 LLM。

[运行示例](#五分钟示例) · [能力地图](#能力地图) · [Agent 接入](#agent-接入) · [证据](#证据与成熟度) · [边界](#边界与非声明) · [贡献](#文档与贡献)

[![CI](https://github.com/0G-Bhqc/fieldmate/actions/workflows/ci.yml/badge.svg)](https://github.com/0G-Bhqc/fieldmate/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-green.svg)](https://www.python.org/)
[![Core: standard library](https://img.shields.io/badge/Core-standard%20library-brightgreen.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

```text
claim → preregistration → external experiment → deterministic verify
                         ↑                           ↓
                         └──── reflect / next experiment
```

本地 `doctor` 可检查 **19 条缺陷记录，其中 16 条有可执行规则**。FieldMate 不替代求解器，也不证明实验结论自动成立；它让“跑之前声明什么、跑之后如何判定”变得明确且可复核。

## 五分钟示例

需要 Python 3.10+。以下示例使用仓库自带的预注册与结果文件，不联网、不训练、不调用模型：

```bash
git clone https://github.com/0G-Bhqc/fieldmate.git
cd fieldmate
python -m pip install -e .
python -B -m fieldmate verify \
  --prereg examples/prereg_exp-pfdenoise-002_conserved.json \
  --results examples/results_exp-pfdenoise-002_conserved.json
```

预期结论摘要：

```text
预注册: exp-pfdenoise-002
结论: 支持 3 条；推翻 0 条；无法判定 0 条
H1 SUPPORTED  |radius_drift(pf_ac_conserved)|=0.11 < |radius_drift(pf_ac)|=0.39
H2 SUPPORTED  |radius_drift(pf_ac_convex)|=0.12 < |radius_drift(pf_ac)|=0.39
H3 SUPPORTED  hausdorff(pf_ac_convex)=0.2418 < hausdorff(none)=0.3418
```

**重要限制：** 这个教学示例的结果没有声明预注册 SHA-256，因此输出为 `binding="unverified"`。它展示兼容模式的判定逻辑，**不是内容绑定证明**；严格模式会拒绝缺失绑定的记录。

机器可读输出：

```bash
python -m fieldmate verify \
  --prereg examples/prereg_exp-pfdenoise-002_conserved.json \
  --results examples/results_exp-pfdenoise-002_conserved.json \
  --format json
```

## 能力地图

| 任务 | 入口 | 输出 |
|---|---|---|
| 查找物理与数值缺陷 | `patterns`、`doctor` | 缺陷记录与适用规则 |
| 比对文献、挖掘缺口 | `compare`、`gaps`、`topics` | 对比矩阵与证据分级 |
| 按阅读目的提取论文 | `read` | Claim / Mechanism / Protocol / Assumption / Gap 阅读卡 |
| 设计可证伪实验 | `design`、`prereg` | 预注册 JSON 与机器自检 |
| 核验实验结果 | `verify` | `SUPPORTED` / `REFUTED` / `INCONCLUSIVE` 及效应量 |
| 诊断负结果 | `reflect` | 物理根因提示与建议补丁 |
| 综合论文体检 | `diagnose`、`breakthrough` | 结构化 Markdown 档案 |

### 创建自己的预注册

```bash
python -m fieldmate prereg --init exp-001 --out prereg.json
python -m fieldmate prereg --prereg prereg.json
python -m fieldmate verify --prereg prereg.json --results results.json
```

判定语义：

- **SUPPORTED**：预注册方向成立，效应量超过声明的分辨率下限。
- **REFUTED**：方向不成立，且没有已知混淆因素可以解释。
- **INCONCLUSIVE**：当前数据不足以区分方法缺陷与分辨率、噪声或发散问题。

这不是“让结果好看”的系统。负结果、缺失变量与混淆因素应原样进入报告。

## Agent 接入

FieldMate 的命令与文件契约是宿主无关的，可接入 Claude Code、Codex、Cursor、Antigravity 或其他智能体框架：

```bash
python -m fieldmate install-skill --host claude
python -m fieldmate install-skill --host codex
python -m fieldmate install-skill --host cursor
python -m fieldmate install-skill --host antigravity
```

也提供可选 MCP 服务：

```bash
python -m pip install '.[mcp]'
python -m fieldmate.mcp.server
```

宿主配置使用可安装的模块入口：

```json
{"mcpServers": {"fieldmate": {"command": "python",
                             "args": ["-m", "fieldmate.mcp.server"]}}}
```

MCP 工具包括 `compare_papers`、`read_card`、`mine_gaps`、`verify_result`、`prereg_init`、`audit_coverage`、`audit_topics`、`evaluate_rules`、`list_patterns`、`check_sources`、`discover_breakthroughs`、`design_experiment`、`diagnose_paper_tool` 与 `reflect_on_experiment`。宿主权限、文件访问和外部执行仍由用户控制。

## 证据与成熟度

| 能力 | 状态 | 范围 |
|---|---|---|
| 缺陷规则与预注册核验 | 离线验证 | 标准库核心；自带端到端示例 |
| 文献比对与缺口挖掘 | 已实现 | 取决于语料覆盖与全文可用性 |
| PDF 阅读与诊断 | 已实现 | 需要可选 PDF 后端 |
| MCP 与技能安装 | 已实现 | 需在目标宿主中单独验证 |
| 规则质量评估 | 有评测入口 | 基于人工标注 gold set，不是普遍正确性证明 |
| 科学结论 | **不由工具保证** | 取决于实验设计、数据与领域判断 |

历史 Windows 记录为 **243 passed、1 skipped**，Ruff 通过；徽章链接到 CI，不在首页写死会过期的测试数。

## 边界与非声明

- **规则是护栏，不是物理模拟器。** FieldMate 不运行外部求解器，不能替代数值收敛、网格无关性或实验验证。
- **判定依赖协议。** 分辨率下限、效应量、对照和缺失值处理必须在实验前声明。
- **绑定状态必须如实报告。** 缺少预注册摘要时，兼容模式结果不能写成强绑定证据。
- **文献缺口不等于研究机会。** 摘要未提及参数可能只是体裁差异；工具用证据等级和退出码限制过度推断。
- **自动建议需要审查。** `design` 与 `reflect` 的输出是候选方案或诊断线索，不应未经检查直接执行。
- 私人论文语料、全文与研究数据仍需单独授权，不应提交到公开仓库。

## 文档与贡献

| 文档 | 用途 |
|---|---|
| [DESIGN.md](docs/DESIGN.md) | 架构与契约 |
| [PLAN_v2.md](docs/PLAN_v2.md) | 后续路线 |
| [WHEELS.md](docs/WHEELS.md) | 构建与分发 |
| [CHANGELOG.md](CHANGELOG.md) | 版本记录 |
| [CONTRIBUTING.md](CONTRIBUTING.md) | 开发与 PR 要求 |

欢迎沿这些方向贡献：

1. 新增 defect family，并配套可执行规则、gold 案例与测试；
2. 为预注册或结果核验补充边界夹具；
3. 改进证据分级和缺失数据处理；
4. 完善宿主安装或 MCP 集成。

修改 verdict 语义、预注册 schema 或规则判定前，请先开 Issue。运行测试与规则评估：

```bash
python -m pip install '.[dev]'
python -m pytest -q -p no:cacheprovider
python -m fieldmate evaluate
```

问题与建议：[GitHub Issues](https://github.com/0G-Bhqc/fieldmate/issues) · 安全：[SECURITY.md](SECURITY.md) · 行为准则：[CODE_OF_CONDUCT.md](.github/CODE_OF_CONDUCT.md)

## 引用

```bibtex
@software{fieldmate2026,
  author = {0G-Bhqc},
  title = {FieldMate: An Agentic Research Copilot and Physics Guardrail for Phase-Field and Geometry Processing},
  year = {2026},
  url = {https://github.com/0G-Bhqc/fieldmate}
}
```

## License

本项目采用 [MIT License](LICENSE)。仓库语料主要是 arXiv 标识与元数据，不再分发论文全文；私人语料和第三方媒体不在 MIT 的自动覆盖范围内。
