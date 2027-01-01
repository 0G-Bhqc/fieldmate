---
name: fieldmate
description: 计算科学与相场/几何处理方向的科研助手（fieldmate CLI 编排说明）。用于横向对比论文、按阅读目的提取阅读卡、对论文做槽位与缺陷对拍、检查语料覆盖、挖掘研究缺口、编写并校验实验预注册、按固定协议核验实验结果及分析负结果。
---

# fieldmate

四步工作流：**读文献与缺陷对拍 → 语料自检与缺口挖掘 → 预注册 → 结果核验与反思**。

分工：

- **判定归脚本**：比对、阈值与三态判定由 `fieldmate` CLI 完成，不手动改判。
- **判断归你**：CLI 输出均为候选与线索，交由人工复核。

## 第 0 步：环境自检

```bash
python -m fieldmate doctor
```

- 退出码 0 → 就绪；`list` 查看缺陷库明细。
- 报 `No module named fieldmate` → 安装 `pip install -e "<fieldmate 仓库根>[pdf]"`。

## 工作流

### ① 读文献与缺陷对拍

```bash
python -m fieldmate read --path <pdf> --purpose beat --l2
python -m fieldmate diagnose --path <pdf> --format markdown --out dossier.md

printf '%s' 'abs:"Allen-Cahn" AND abs:"surface reconstruction"' > q.txt
python -m fieldmate compare --query-file q.txt --fulltext --format markdown
```

- 不带 `--fulltext` 时，对比表中分辨率/时间步等列几乎全为空，必须注明仅反映**摘要层面**。
- `read --refine-assumptions --llm-cmd "<命令>"` 可选启用 LLM 候选精筛，输出经脚本逐字核对原文。

### ② 语料自检（gaps 前必做）

```bash
python -m fieldmate coverage --corpus fieldmate/libraries/corpus_bulk.json
python -m fieldmate topics   --corpus fieldmate/libraries/corpus_bulk.json
```

- `coverage` 退出码 3 表示存在未覆盖技术线，需明确下调结论强度。

### ③ 挖掘精进点

```bash
python -m fieldmate gaps --corpus fieldmate/libraries/corpus_bulk.json --min-n 8 --format markdown
```

- 退出码 4 表示无 STRONG 级候选，不得据此立项。

### ④ 预注册、核验与负结果反思

```bash
python -m fieldmate prereg --init --out experiments/exp-001.json
python -m fieldmate prereg --prereg experiments/exp-001.json
python -m fieldmate verify --prereg experiments/exp-001.json --results results.json
python -m fieldmate reflect --prereg experiments/exp-001.json --results results.json --format markdown
```

- 核验为三态：`SUPPORTED` / `REFUTED` / `INCONCLUSIVE`。
- 退出码 5 表示存在假设被推翻，应如实报告负结果，不得修改指标或更换基线。

## 退出码

| 码 | 含义 |
|---|---|
| 0 | 成功（`gaps`：存在 STRONG 级候选） |
| 1 | 校验失败（无论文、schema 不符或绑定失败） |
| 2 | 数据源失败（arXiv 不可达 / PDF 解析失败） |
| 3 | 参数错误；`coverage` 下表示语料存在未覆盖项 |
| 4 | `gaps`：无 STRONG 级候选 |
| 5 | `verify` / `reflect`：存在假设被推翻 |
