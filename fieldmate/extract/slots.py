"""全文五槽抽取（L2）：从论文正文中抽取候选句，不做自动判断。"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

__all__ = ["Slot", "PaperSlots", "extract_slots", "cross_assumptions",
           "SECTION_MAP", "ASSUMPTION_MARKERS"]

# 可选尾描述允许 "3. Numerical discretization for 3D reconstruction" 这类标题。
_TAIL = r"(?:\s+(?:for|of|on|in|to|with|via|and)\s+[\w\- ]+)?"
SECTION_PATTERNS = [
    ("abstract",   r"^(?:an\s+)?abstract\s*[:.]?\s*$"),
    ("intro",      r"^(?:\d+\.?)?\s*introduction\s*[:.]?\s*$"),
    ("related",    r"^(?:\d+\.?)?\s*related\s+work\s*[:.]?\s*$"),
    ("method",     r"^(?:\d+(?:\.\d+)*\.?\s+)?"
                   r"(?:numerical\s+(?:discretization|method|formulation|scheme)|"
                   r"discretization|formulation|governing\s+equations?|"
                   r"proposed\s+(?:method|model|approach)|methodology|algorithm|"
                   r"mathematical\s+\w+)\s*[:.]?\s*" + _TAIL + r"\s*$"),
    ("experiment", r"^(?:\d+(?:\.\d+)*\.?\s+)?"
                   r"(?:numerical\s+(?:experiments?|results?)|experiments?|results?|"
                   r"evaluation|simulations?)\s*[:.]?\s*" + _TAIL + r"\s*$"),
    ("method",     r"^(?:\d+(?:\.\d+)*\.?\s+)?"
                   r"(?:architecture|network\s+architecture|model\s+design|"
                   r"framework|formulation|training|optimiz\w*|implementation|"
                   r"our\s+approach|the\s+proposed\s+\w+|preliminaries|"
                   r"problem\s+formulation|mathematical\s+\w+)\s*[:.]?\s*"
                   + _TAIL + r"\s*$"),
    ("experiment", r"^(?:\d+(?:\.\d+)*\.?\s+)?"
                   r"(?:experimental\s+\w+|experiments?|results?|ablation(?:\s+study)?|"
                   r"datasets?|data\s+description|benchmark|evaluation|simulations?|"
                   r"case\s+stud(?:y|ies)|performance)\s*[:.]?\s*" + _TAIL + r"\s*$"),
    ("related",    r"^(?:\d+(?:\.\d+)*\.?\s+)?"
                   r"(?:related\s+work|background|prior\s+work|related\s+studies)\s*"
                   r"[:.]?\s*" + _TAIL + r"\s*$"),
    ("conclusion", r"^(?:\d+(?:\.\d+)*\.?\s+)?"
                   r"(?:conclusions?|discussion|summary|future\s+work|limitations?|"
                   r"outlook|final\s+remarks)\s*[:.]?\s*" + _TAIL + r"\s*$"),
    ("ref",        r"^(?:references|bibliography)\s*$"),
]

SECTION_MAP: dict[str, tuple[str, ...]] = {
    "Claim": ("abstract", "intro", "conclusion"),
    "Mechanism": ("method",),
    "Evidence": ("experiment", "abstract", "intro"),
    "Assumption": ("method", "intro", "experiment", "conclusion"),
    "Protocol": ("experiment", "method", "abstract"),
    "Gap": ("conclusion", "experiment", "intro"),
}

ASSUMPTION_MARKERS = [
    r"we assume", r"\bassum(?:e|es|ing|ption|ptions|t)\b", r"assuming",
    r"under the assumption", r"is well[- ]known that", r"it is well[- ]known",
    r"we neglect", r"we ignore", r"\bneglect\w*\s+the", r"\bignor(?:e|es|ing)\s+the",
    r"restrict(?:ed|ing|s)?\s+to\s+(?:our|the)\s+(?:case|study|work|isotropic|2D|3D)",
    r"we consider only", r"for simplicity", r"provided that", r"as long as",
    r"is beyond the scope", r"is left (?:to|for) future", r"remains? (?:open|an open)",
    r"for (?:ease|convenience) of (?:presentation|discussion)",
]
GAP_MARKERS = [
    r"\blimitation", r"\bdrawback", r"\bhowever\b", r"\bnevertheless",
    r"\bin future work\b", r"\bfuture (?:work|research|extensions?)\b",
    r"\bremains? (?:open|challenging|an open)", r"\bextend\w*\s+to\b",
    r"does not (?:consider|handle|account|address|guarantee)",
    r"cannot be (?:applied|extended|guaranteed)", r"is (?:not|yet) (?:been )?general",
    r"\bwe do not\b", r"\bout of scope\b", r"\bfails? to\b",
    r"\bnot (?:always|guaranteed|sufficient)\b",
]
CLAIM_MARKERS = [
    r"we (?:propose|present|introduce|develop|derive|design|construct)\b",
    r"this (?:paper|work) (?:proposes|presents|introduces|addresses|investigates)",
    r"we (?:show|demonstrate|prove) that",
]
PROTOCOL_MARKERS = [
    r"we (?:conduct|perform|carry out|run) (?:the )?(?:experiments?|simulations?|tests?|cases?)",
    r"experiments? (?:are|were) (?:conducted|carried out|performed|done)",
    r"we (?:evaluate|compare|benchmark|test|apply) (?:it|the|our|on|against|to)",
    r"we use the (?:following )?(?:dataset|benchmark|model|test|scheme)",
    r"the (?:error|accuracy|metric|measure) is (?:measured|computed|defined|evaluated)",
    r"we (?:set|choose|take|adopt|employ)\s+the\s+\w+",
    r"the (?:grid|mesh|resolution|time step|step size|domain) (?:is|are|of|as) ",
    r"\bN\s*=\s*N\s*[xyz]\b", r"h\s*=\s*[\d(]", r"Δt\s*=|∆t\s*=",
]

_MECHANISM_RE = re.compile(
    r"(is|are) (?:given by|governed by|defined by|written as|solved|"
    r"integrated|discretized|formulated|described as|computed as)",
    re.IGNORECASE,
)
CLEAN = re.compile(r"\s+")
_SENT = re.compile(r"(?<=[.!?])\s+|\n+")
_LEAD_NUM = re.compile(r"^(?:\(?\d+(?:\.\d+)*\)?\.?|[IVXLC]+\.?|[A-H]\.)\s+")
_MD_HEADING = re.compile(r"^#{1,6}\s+(\S.*?)\s*$")

# 从 SECTION_PATTERNS 统一派生关键词前缀，避免双份词表漂移。
_HEAD_PREFIX: list[tuple[str, re.Pattern[str]]] = [
    (name, re.compile(pat.replace(_TAIL, "").replace(r"\s*$", "") + r"\s*[:.]?\s*",
                      re.IGNORECASE))
    for name, pat in SECTION_PATTERNS
]

# 裸文本无编号且同行带正文时，仅信任结构性标题以免续行误判为章节。
_STRUCTURAL = re.compile(
    r"^(?:abstract|introduction|related\s+work|conclusions?|discussion|summary|"
    r"future\s+work|limitations?|references|bibliography|background)$"
)

_SLOT_MARKERS: dict[str, list[str] | None] = {
    "Claim": CLAIM_MARKERS,
    "Mechanism": None,
    "Evidence": PROTOCOL_MARKERS,
    "Assumption": ASSUMPTION_MARKERS,
    "Protocol": PROTOCOL_MARKERS,
    "Gap": GAP_MARKERS,
}


def _heading_at(line: str) -> tuple[str, int] | None:
    """判断行首是否为章节标题，返回 (section_name, body_start_offset)。"""
    s = line.lstrip()
    if not s:
        return None
    md = _MD_HEADING.match(s)
    if md:
        inner = re.sub(r"^[_*\s]+|[_*\s]+$", "", md.group(1))
        lm = _LEAD_NUM.match(inner)
        if lm:
            inner = inner[lm.end():]
        for name, pat in _HEAD_PREFIX:
            if pat.match(inner):
                return name, len(line)
        return None

    lead = _LEAD_NUM.match(s)
    pos = lead.end() if lead else 0
    body = s[pos:]
    for name, pat in _HEAD_PREFIX:
        m = pat.match(body)
        if not m:
            continue
        head = body[:m.end()]
        if len(head) > 90 or len(head.split()) > 14:
            continue
        off = pos + m.end()
        kw = re.sub(r"[\s:.]+$", "", m.group(0).strip().lower())
        line_final = m.end() >= len(body.rstrip())
        if not (lead or line_final or _STRUCTURAL.match(kw)):
            return None
        return name, off
    return None


def _sentences(text: str, min_len: int = 30, max_len: int = 400) -> list[str]:
    out = []
    for s in _SENT.split(text):
        cleaned = CLEAN.sub(" ", s).strip()
        if min_len <= len(cleaned) <= max_len:
            out.append(cleaned)
    return out


def _sections(text: str) -> list[tuple[str, str]]:
    """按行首章节标题切分文本并合并相邻同名段；覆盖不足 30% 时退回全文。"""
    lines = text.splitlines()
    marks: list[tuple[int, str, int]] = []
    for i, line in enumerate(lines[:4000]):
        hit = _heading_at(line)
        if hit:
            marks.append((i, hit[0], hit[1]))
    merged: list[tuple[int, str, int]] = []
    for m in marks:
        if merged and merged[-1][1] == m[1]:
            continue
        if any(x[1] == m[1] for x in merged):
            continue
        merged.append(m)
    if not merged:
        return [("abstract", text)]

    secs: list[tuple[str, str]] = []
    for k, (start, name, off) in enumerate(merged):
        end = merged[k + 1][0] if k + 1 < len(merged) else len(lines)
        if off < len(lines[start]):
            # 标题与首段同行时只取偏移后的正文，避免重复拼接。
            body = "\n".join([lines[start][off:].strip()] + lines[start + 1:end])
        else:
            body = "\n".join(lines[start + 1:end])
        if name != "ref":
            secs.append((name, body))
    if sum(len(b) for _, b in secs) < 0.3 * len(text):
        return [("abstract", text)]
    return secs


def _has(sent: str, markers: list[str]) -> str | None:
    low = sent.lower()
    for m in markers:
        if re.search(m, low):
            return m
    return None


@dataclass
class Slot:
    name: str = ""
    items: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "n": len(self.items), "items": self.items}


@dataclass
class PaperSlots:
    paper_id: str
    title: str
    sections: list[str] = field(default_factory=list)
    n_chars: int = 0
    slots: dict[str, Slot] = field(default_factory=dict)
    degraded_slots: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "paper_id": self.paper_id,
            "title": self.title,
            "sections": self.sections,
            "n_chars": self.n_chars,
            "degraded_slots": self.degraded_slots,
            "slots": {k: v.to_dict() for k, v in self.slots.items()},
        }


def extract_slots(paper, text: str, per_slot: int = 4) -> PaperSlots:
    """从全文抽五槽候选句（只抽不判）。目标章节未检出时按槽放宽到全文。"""
    ps = PaperSlots(paper_id=paper.id, title=paper.title, n_chars=len(text or ""))
    if not text:
        return ps
    secs = _sections(text)
    ps.sections = [n for n, _ in secs]

    present = {n for n, _ in secs}
    whole_text_fallback = len(secs) == 1 and secs[0][0] == "abstract" and len(text) > 8000
    every_section = tuple(n for n, _ in secs)
    allowed_for: dict[str, tuple[str, ...]] = {}
    for slot, want in SECTION_MAP.items():
        got = tuple(n for n in want if n in present)
        if got and not whole_text_fallback:
            allowed_for[slot] = got
        else:
            allowed_for[slot] = every_section
            ps.degraded_slots.append(slot)

    buckets: dict[str, list[dict[str, Any]]] = {k: [] for k in SECTION_MAP}
    for name, body in secs:
        for sent in _sentences(body):
            for slot, allowed in allowed_for.items():
                if name not in allowed:
                    continue
                if slot == "Mechanism":
                    ok = bool(_MECHANISM_RE.search(sent))
                    m = "mechanism"
                else:
                    m = _has(sent, _SLOT_MARKERS[slot] or [])
                    ok = m is not None
                if not ok:
                    continue
                key = " ".join(sorted(set(sent.lower().split())))[:120]
                if any(b.get("key") == key for b in buckets[slot]):
                    continue
                buckets[slot].append({"sentence": sent, "section": name, "marker": m, "key": key})

    for slot, items in buckets.items():
        ps.slots[slot] = Slot(
            name=slot,
            items=[{k: v for k, v in b.items() if k != "key"} for b in items[:per_slot]],
        )
    return ps


def cross_assumptions(slots_list: list[PaperSlots], min_papers: int = 2) -> list[dict]:
    """按前 8 词集合粗筛跨论文共享假设（结果需人工复核）。"""
    counts: Counter = Counter()
    where: dict[str, list[str]] = {}
    for ps in slots_list:
        for it in ps.slots.get("Assumption", Slot()).items:
            key = " ".join(sorted(set(it["sentence"].lower().split())[:8]))
            counts[key] += 1
            where.setdefault(key, []).append(ps.paper_id)
    return [{"shared_by": n, "papers": where[k], "key": k}
            for k, n in counts.most_common() if n >= min_papers]
