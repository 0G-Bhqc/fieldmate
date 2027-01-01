"""fieldmate.research — 文献槽位提取与缺陷模式对拍。"""

from .diagnose import (
    DiagnosticDossier,
    diagnose_paper,
    dossier_markdown,
)

__all__ = [
    "DiagnosticDossier",
    "diagnose_paper",
    "dossier_markdown",
]
