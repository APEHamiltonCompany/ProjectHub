from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable, Optional

from . import notes
from .models import Email, Project

SO_RE = re.compile(r"(?<![A-Za-z0-9])SO[-\s]?(\d{6})(?![A-Za-z0-9])", re.I)
QTE_RE = re.compile(r"(?<![A-Za-z0-9])QTE[-\s]?(\d{6})(?![A-Za-z0-9])", re.I)
PROJECT_RE = re.compile(r"(?<![A-Za-z0-9])(02\d{5})(?:-\d{3})?(?![A-Za-z0-9])")
LEVEL_RE = re.compile(r"^L\dR?$", re.I)
ASSIGNMENT_PREFIX_RE = re.compile(r"^\s*(?:(?:re|fw|fwd)\s*:\s*)*", re.I)
ILLEGAL_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
ARCHIVE_DIR = "_Archive"
TASKS_DIR = "My Tasks"
REASSIGNED_DIR = "_Reassigned"
TRT_DIR = "TRT"
LAYOUT_FLAT = "flat"
LAYOUT_CUSTOMER = "customer/so"
LAYOUTS = (LAYOUT_FLAT, LAYOUT_CUSTOMER)


def is_reserved_dir(name: str) -> bool:
    return str(name).strip().lower() in (ARCHIVE_DIR.lower(), TASKS_DIR.lower(), REASSIGNED_DIR.lower(), TRT_DIR.lower())


def extract_keys(text: str) -> dict[str, set[str]]:
    text = text or ""
    return {
        "so": {"SO-" + m.group(1) for m in SO_RE.finditer(text)},
        "qte": {"QTE-" + m.group(1) for m in QTE_RE.finditer(text)},
        "project_no": {m.group(1) for m in PROJECT_RE.finditer(text)},
    }


def has_keys(keys: dict[str, set[str]]) -> bool:
    return any(keys.values())


def strip_assignment_prefix(subject: str) -> str:
    text = ASSIGNMENT_PREFIX_RE.sub("", subject or "").strip()
    while re.match(r"^project\s+assignment\s*-", text, re.I):
        text = re.sub(r"^project\s+assignment\s*-\s*", "", text, flags=re.I).strip()
    return text


def addressed_to_me(to: str, me: dict | None) -> Optional[bool]:
    """True when the To line names me (email, "First Last" or "Last, First"); None if I am not configured."""
    name = re.sub(r"\s+", " ", str((me or {}).get("name") or "")).strip().lower()
    email = str((me or {}).get("email") or "").strip().lower()
    if not name and not email:
        return None
    line = re.sub(r"\s+", " ", str(to or "")).lower()
    if email and email in line:
        return True
    if name:
        if re.search(r"(^|[;,<\"'(]\s*)%s(\s*$|\s*[;,>\"')])" % re.escape(name), line):
            return True
        parts = name.split(" ")
        if len(parts) > 1:
            flipped = "%s, %s" % (parts[-1], " ".join(parts[:-1]))
            if flipped in line:
                return True
    return False


def parse_assignment_subject(subject: str) -> dict:
    text = strip_assignment_prefix(subject).strip().strip("*").strip()
    parts = [p.strip() for p in text.split("|")]
    if len(parts) == 1:
        parts = [p.strip() for p in re.split(r"\s{2,}|\s_\s", text) if p.strip()]
    result = {
        "customer": "",
        "so": [],
        "qte": [],
        "project_no": "",
        "description": "",
        "level": "",
    }
    if not parts:
        return result
    result["customer"] = parts[0].strip()
    if len(parts) > 1:
        keys = extract_keys(parts[1])
        result["so"] = sorted(keys["so"])
        result["qte"] = sorted(keys["qte"])
    if len(parts) > 2:
        match = PROJECT_RE.search(parts[2])
        if match:
            result["project_no"] = match.group(1)
    if len(parts) > 3:
        result["description"] = parts[3].strip()
    if len(parts) > 4 and LEVEL_RE.match(parts[4].strip()):
        result["level"] = parts[4].strip().upper()
    return result


def sanitize_name(name: str) -> str:
    cleaned = ILLEGAL_RE.sub("", name or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip().rstrip(".")
    return cleaned or "Project"


def select_note(folder: str | Path) -> Optional[str]:
    folder = Path(folder)
    try:
        entries = list(folder.iterdir())
    except OSError:
        return None
    md_files = [p for p in entries if p.suffix.lower() == ".md" and notes.lp(p).is_file()]
    if not md_files:
        return None
    for path in md_files:
        if path.stem == folder.name:
            return str(path)
    if len(md_files) == 1:
        return str(md_files[0])
    return str(max(md_files, key=lambda p: notes.lp(p).stat().st_mtime))


def project_from_folder(folder: str | Path, customer: str = "", group: str = "") -> Project:
    folder = Path(folder)
    name = folder.name
    note_path = select_note(folder)
    project = Project(folder=str(folder), name=name, note_path=note_path)
    keys = extract_keys(name)
    if note_path:
        keys["so"] |= extract_keys(Path(note_path).stem)["so"]
        keys["qte"] |= extract_keys(Path(note_path).stem)["qte"]
        keys["project_no"] |= extract_keys(Path(note_path).stem)["project_no"]
        try:
            text, _nl, _bom, _enc = notes.read_text(note_path)
            data, _raw, _body = notes.split_frontmatter(text)
        except OSError:
            data = {}
        if data:
            project.customer = str(data.get("customer") or "")
            project.level = str(data.get("level") or "")
            project.stage_manual = str(data.get("stage_manual") or "").strip()
            project.stage_manual_source = str(data.get("stage_manual_source") or "").strip() if project.stage_manual else ""
            project.stage = project.stage_manual or str(data.get("stage") or "Unknown")
            project.assigned = str(data.get("assigned") or "")
            project.id_prefix = str(data.get("id_prefix") or "").strip()
            project.so_dismissed = sorted(
                {key for value in data.get("so_dismissed") or [] for key in extract_keys(str(value))["so"]}
            )
            pn = data.get("project_no")
            if pn:
                keys["project_no"] |= set(extract_keys(str(pn))["project_no"]) or {str(pn)}
            for value in data.get("so") or []:
                keys["so"] |= extract_keys(str(value))["so"]
            for value in data.get("qte") or []:
                keys["qte"] |= extract_keys(str(value))["qte"]
    project.so = sorted(keys["so"])
    project.qte = sorted(keys["qte"])
    project.project_no = sorted(keys["project_no"])[0] if keys["project_no"] else ""
    if group:
        project.customer = "%s - %s" % (customer, group)
    if not project.customer:
        project.customer = customer or name.split("  ")[0].split(" SO-")[0].split(" QTE-")[0].strip()
    return project


def _subdirs(folder: Path, excluded: set[str]) -> list[Path]:
    try:
        entries = sorted(folder.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return []
    return [
        entry
        for entry in entries
        if entry.is_dir()
        and not entry.name.startswith(".")
        and entry.name.strip().lower() not in excluded
        and not is_reserved_dir(entry.name)
    ]


def is_customer_dir(folder: Path) -> bool:
    """A vault child is a customer folder when its own name has no SO/QTE/project number
    but at least one of its subfolders does (the <vault>/<Customer>/SO-###### layout)."""
    if has_keys(extract_keys(folder.name)):
        return False
    return any(has_keys(extract_keys(sub.name)) for sub in _subdirs(folder, set()))


def project_dirs(
    vault: str | Path, exclude_folders: Iterable[str] = (), layout: str = LAYOUT_FLAT
) -> list[tuple[Path, str]]:
    """(project folder, customer folder name or "") for flat and customer/SO layouts.

    customer/so: a vault child whose name has an SO/QTE/project number is a (legacy flat)
    project; every other child is a customer folder. Its subfolders are projects when their
    name has an SO/QTE/project number or they hold a .md note (skips Logs, BACKUP, ...). Any other
    subfolder is a group (Genentech/Proteus): its subfolders with a number are projects too.
    flat: children are projects unless they look like customer folders (is_customer_dir)."""
    vault = Path(vault)
    excluded = {name.strip().lower() for name in exclude_folders or []}
    if not vault.is_dir():
        return []
    rows: list[tuple[Path, str]] = []
    for entry in _subdirs(vault, excluded):
        if layout == LAYOUT_CUSTOMER:
            customer = not has_keys(extract_keys(entry.name))
        else:
            customer = is_customer_dir(entry)
        if customer:
            for sub in _subdirs(entry, excluded):
                if layout != LAYOUT_CUSTOMER or has_keys(extract_keys(sub.name)) or select_note(sub):
                    rows.append((sub, entry.name))
                else:
                    rows.extend((inner, entry.name) for inner in _subdirs(sub, excluded) if has_keys(extract_keys(inner.name)))
        else:
            rows.append((entry, ""))
    return rows


def relative_folder(vault: str | Path, folder: str | Path) -> str:
    try:
        return Path(folder).relative_to(Path(vault)).as_posix()
    except ValueError:
        return Path(folder).name


def build_projects(
    vault: str | Path, exclude_folders: Iterable[str] = (), layout: str = LAYOUT_FLAT
) -> list[Project]:
    return [
        project_from_folder(folder, customer, folder_group(folder, customer))
        for folder, customer in project_dirs(vault, exclude_folders, layout)
    ]


def folder_group(folder: str | Path, customer: str) -> str:
    """The group folder between the customer folder and the project (Genentech/Proteus/SO-...), or ""."""
    parent = Path(folder).parent.name
    return parent if customer and parent and parent != customer else ""


def group_dirs(customer_folder: str | Path) -> list[Path]:
    """Group folders under a customer folder: no number, no .md note, at least one numbered subfolder."""
    return [
        sub
        for sub in _subdirs(Path(customer_folder), set())
        if not has_keys(extract_keys(sub.name))
        and not select_note(sub)
        and any(has_keys(extract_keys(inner.name)) for inner in _subdirs(sub, set()))
    ]


def build_index(projects: Iterable[Project]) -> dict[str, dict[str, Project]]:
    """Number -> project. Active projects win over archived ones. A 020 number shared by several active projects
    maps to none of them (one 020 part is reused across customers and orders, so it cannot say which)."""
    projects = list(projects)
    ordered = [p for p in projects if not p.archived] + [p for p in projects if p.archived]
    index: dict[str, dict[str, Project]] = {"project_no": {}, "so": {}, "qte": {}}
    active_owners: dict[str, int] = {}
    for project in ordered:
        if project.project_no:
            if not project.archived:
                active_owners[project.project_no] = active_owners.get(project.project_no, 0) + 1
            index["project_no"].setdefault(project.project_no, project)
        for value in project.so:
            index["so"].setdefault(value, project)
        for value in project.qte:
            index["qte"].setdefault(value, project)
    for number, count in active_owners.items():
        if count > 1:
            index["project_no"].pop(number, None)
    return index


def match_email(email: Email, index: dict[str, dict[str, Project]]) -> tuple[Optional[Project], dict[str, set[str]]]:
    """SO first, then QTE, then the 020 number (see build_index for when a 020 number matches)."""
    keys = extract_keys(email.subject)
    body_keys = extract_keys(email.body_text)
    for name in ("so", "qte", "project_no"):
        keys[name] |= body_keys[name]
    for so in sorted(keys["so"]):
        if so in index["so"]:
            return index["so"][so], keys
    for qte in sorted(keys["qte"]):
        if qte in index["qte"]:
            return index["qte"][qte], keys
    for project_no in sorted(keys["project_no"]):
        if project_no in index["project_no"]:
            return index["project_no"][project_no], keys
    return None, keys


def same_order(keys: dict, taken: dict) -> bool:
    """Whether numbers (an assignment, a sheet row, a schedule item) name an order that is already taken: an SO or
    QTE in common. The 020 number only counts when there is no SO or QTE to compare: two orders with the same
    020 part are two projects."""
    so, qte = set(keys.get("so") or ()), set(keys.get("qte") or ())
    if so or qte:
        return bool(so & set(taken.get("so") or ()) or qte & set(taken.get("qte") or ()))
    return bool(set(keys.get("project_no") or ()) & set(taken.get("project_no") or ()))


def parsed_keys(parsed: dict) -> dict[str, set[str]]:
    """A pending entry's parsed numbers in extract_keys form."""
    parsed = parsed or {}
    return {
        "so": set(parsed.get("so") or ()),
        "qte": set(parsed.get("qte") or ()),
        "project_no": {str(parsed["project_no"])} if parsed.get("project_no") else set(),
    }


def project_numbers(projects: Iterable[Project]) -> dict[str, set[str]]:
    projects = list(projects)
    return {
        "so": {value for p in projects for value in p.so},
        "qte": {value for p in projects for value in p.qte},
        "project_no": {p.project_no for p in projects if p.project_no},
    }


def assign_keys(projects: list[Project], vault: str | Path, fixed: dict[str, str] | None = None) -> list[dict]:
    """Give every project a unique hub_key. fixed: {project folder: key} kept as they are (archived projects).
    Others get their Sales Order key (Project.key); when two folders would share one, each gets it qualified by
    its folder ("SO-277011 (Neogenomics)") so no project page ever opens another project. Returns the clashes."""
    fixed = fixed or {}
    for project in projects:
        project.hub_key = fixed.get(str(project.folder), "")
    reserved = {p.hub_key for p in projects if p.hub_key}
    groups: dict[str, list[Project]] = {}
    for project in projects:
        if not project.hub_key:
            groups.setdefault(project.key, []).append(project)
    clashes = []
    for base, found in groups.items():
        if len(found) == 1 and base not in reserved:
            found[0].hub_key = base
            continue
        for project in found:
            rel = relative_folder(vault, project.folder)
            parts = [part for part in rel.split("/") if part.strip().lower() != base.lower()] or [rel]
            key = "%s (%s)" % (base, " - ".join(parts))
            candidate, count = key, 2
            while candidate in reserved:
                candidate = "%s %d" % (key, count)
                count += 1
            project.hub_key = candidate
            reserved.add(candidate)
        clashes.append({"number": base, "folders": sorted(relative_folder(vault, p.folder) for p in found)})
    return clashes


def folder_layout(cfg: dict) -> str:
    value = str((cfg or {}).get("project_folder_layout") or LAYOUT_FLAT).strip().lower()
    return value if value in LAYOUTS else LAYOUT_FLAT


def folder_name_for(
    customer: str, so: list[str], qte: list[str], project_no: str, layout: str = LAYOUT_FLAT
) -> str:
    ident = so[0] if so else (qte[0] if qte else "")
    if layout == LAYOUT_CUSTOMER:
        leaf = sanitize_name(ident or project_no or "Project")
        return sanitize_name(customer or "Unknown Customer") + "/" + leaf
    parts = [customer, ident, project_no]
    return sanitize_name(" ".join(p for p in parts if p))


def split_folder(raw: str) -> list[str]:
    """Split a vault-relative project folder ("Name", "Customer/Name" or "Customer/Group/Name"); [] if invalid."""
    parts = [p.strip() for p in re.split(r"[\\/]", str(raw or ""))]
    if not 1 <= len(parts) <= 3 or any(p in ("", ".", "..") for p in parts):
        return []
    return [sanitize_name(p) for p in parts]
