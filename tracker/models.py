from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Optional


@dataclass
class Email:
    message_id: str
    subject: str
    sender: str
    to: str
    cc: str
    date: datetime
    body_text: str
    source_path: str = ""
    entry_id: str = ""
    end: datetime | None = None


@dataclass
class Task:
    id: str
    title: str
    stage: str = ""
    due: Optional[date] = None
    done: bool = False
    done_date: Optional[date] = None
    trigger_date: Optional[date] = None
    project_no: str = ""
    source: str = "tracker"
    mark: str = " "
    note: str = ""
    parent: str = ""
    milestone: bool = False
    mandatory: bool = False
    due_source: str = ""

    @property
    def status(self) -> str:
        if self.mark == "-":
            return "not needed"
        return "done" if self.done else "open"


@dataclass
class Project:
    folder: str
    name: str
    note_path: Optional[str] = None
    customer: str = ""
    project_no: str = ""
    so: list[str] = field(default_factory=list)
    qte: list[str] = field(default_factory=list)
    level: str = ""
    stage: str = "Unknown"
    stage_manual: str = ""
    stage_manual_source: str = ""
    id_prefix: str = ""
    so_dismissed: list[str] = field(default_factory=list)
    assigned: str = ""
    tasks: list[Task] = field(default_factory=list)
    triggers: dict[str, date] = field(default_factory=dict)
    schedule_source: str = ""
    test_date: str = ""
    schedule_mine: bool | None = None
    schedule_project: str = ""
    schedule_unlinked: bool = False
    archived: bool = False
    hub_key: str = ""

    @property
    def key(self) -> str:
        """The hub's id for the project: hub_key when the scan fixed one (archived projects keep their old key,
        clashing folders get a qualified one), else the Sales Order (see base_key)."""
        return self.hub_key or base_key(self.name, self.so, self.qte, self.project_no)


SO_IN_NAME_RE = re.compile(r"(?<![A-Za-z0-9])SO[-\s]?(\d{6})(?![A-Za-z0-9])", re.I)
QTE_IN_NAME_RE = re.compile(r"(?<![A-Za-z0-9])QTE[-\s]?(\d{6})(?![A-Za-z0-9])", re.I)


def base_key(name: str, so: list[str], qte: list[str], project_no: str) -> str:
    """Projects are keyed by Sales Order, never by the 020 number (one 020 part is reused across customers and
    orders): the first SO in the folder name, else the note's first SO, then the QTE the same way, then the 020
    number (old folders named only by it), then the folder name."""
    found = SO_IN_NAME_RE.search(name or "")
    if found:
        return "SO-" + found.group(1)
    if so:
        return sorted(so)[0]
    found = QTE_IN_NAME_RE.search(name or "")
    if found:
        return "QTE-" + found.group(1)
    if qte:
        return sorted(qte)[0]
    return project_no or name
