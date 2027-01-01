"""文献槽位提取与缺陷模式对拍报告。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ..extract.disclose import reading_card_l1, reading_card_l2
from ..extract.slots import extract_slots
from ..match.patterns import load_library, load_rules, match_paper
from ..sources.arxiv import Paper
from ..sources.local import parse_pdf

__all__ = ["DiagnosticDossier", "diagnose_paper", "dossier_markdown"]


@dataclass
class DiagnosticDossier:
    paper_id: str
    paper_path: str
    reading_card: dict[str, Any] = field(default_factory=dict)
    matched_defects: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def diagnose_paper(
    path: str | Path,
    purpose: str = "beat",
    library_path: str | None = None,
    rules_path: str | None = None,
) -> DiagnosticDossier:
    """对单篇论文执行槽位提取与缺陷模式对拍。"""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"论文文件不存在：{p}")

    text, _backend = parse_pdf(p)
    if not text:
        raise ValueError(f"无法从该 PDF 提取文本内容：{p}")

    paper_id = p.stem
    paper = Paper(id=paper_id, title=paper_id, abstract=text[:1000])

    slots = extract_slots(paper, text, per_slot=4)
    card = reading_card_l1(slots)
    card.update(reading_card_l2(slots))

    lib = load_library(library_path)
    rules = load_rules(rules_path)
    matched = match_paper(paper, text, lib, rules)
    by_id = {item["id"]: item for item in lib}
    rule_map = {r["id"]: r for r in rules.get("rules", [])}
    matched_defects = []
    for d_id in matched.hit_ids:
        item = by_id.get(d_id)
        if item is None:
            continue
        matched_defects.append({
            "id": d_id,
            "title": item["title"],
            "category": item.get("class", "unknown"),
            "severity": item.get("severity", "MEDIUM"),
            "pattern": rule_map.get(d_id, {}).get("pattern", ""),
            "description": item.get("detection", ""),
        })

    return DiagnosticDossier(
        paper_id=paper_id,
        paper_path=str(p),
        reading_card=card,
        matched_defects=matched_defects,
    )


def dossier_markdown(dossier: DiagnosticDossier) -> str:
    """渲染槽位提取与缺陷模式对拍 Markdown 报告。"""
    lines = [
        "# 论文槽位与缺陷模式体检报告",
        f"- **目标论文**：`{dossier.paper_id}` (`{dossier.paper_path}`)",
        f"- **检出潜在缺陷数**：{len(dossier.matched_defects)} 项",
        "",
        "## 一、核心槽位提取 (Reading Card)",
    ]
    rc = dossier.reading_card
    for idx, slot_name in enumerate(("protocol", "mechanism", "assumption", "gap", "claim"), 1):
        slot_data = rc.get(slot_name, {})
        title = slot_data.get("title", slot_name.capitalize())
        candidates = slot_data.get("candidates", [])
        lines.append(f"### 1.{idx} {title} ({slot_name})")
        if candidates:
            lines.extend(f"- > {c}" for c in candidates[:3])
        else:
            lines.append("- *(未抽取到显式候选句)*")
        lines.append("")

    lines.append("## 二、缺陷模式对拍 (Defect Pattern Audit)")
    if dossier.matched_defects:
        lines.append("| 缺陷 ID | 分类 | 严重度 | 缺陷描述 |")
        lines.append("|---|---|:---:|---|")
        for d in dossier.matched_defects:
            lines.append(
                f"| **`{d['id']}`** | `{d['category']}` | `{d['severity']}` | {d['title'][:40]} |"
            )
    else:
        lines.append("未检测到显式的已知高危数值缺陷模式。")
    return "\n".join(lines)
