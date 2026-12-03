from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit

from . import matcher, notes
from .models import Email, Project
from .sources import ape_sheet

TRT_DIR = matcher.TRT_DIR
STAGE = "TRTs"
KEY_PREFIX = "TRT-"
SUBJECT_RE = re.compile(r"^\s*TRT\s*\|", re.I)
RESPONSE_RE = re.compile(r"TRT\s+Response\s+Needed\s+by\s*:?\s*(\d[\d/.\- ]*\d)", re.I)
CPR_RE = re.compile(r"Link\s+to\s+CPR[^:\n]*:(.{0,300}?)(https?://[^\s<>\"']+)", re.I | re.S)
REQUEST_START_RES = (
    re.compile(r"review\s+the\s+CPR\s+linked\s+below\.?", re.I),
    re.compile(r"Hi\s+TRT\s*[,:!]?", re.I),
)
REQUEST_END_RES = (
    re.compile(r"A\s+pre-?\s*sales?\s+Design\s+Review", re.I),
    re.compile(r"Pricing\s+Needed", re.I),
    re.compile(r"TRT\s+Response\s+Needed", re.I),
    re.compile(r"Link\s+to\s+CPR", re.I),
)
DATE_FORMATS = ("%d%b%Y", "%Y %m %d", "%Y-%m-%d", "%m-%d-%Y", "%m/%d/%Y", "%m-%d-%y", "%m/%d/%y", "%Y/%m/%d", "%m.%d.%Y")
REQUEST_LIMIT = 1500
SHEET_FIELDS = ("tab", "row", "customer", "sk", "description", "so_status", "comments", "need_by", "assigned", "project_page")


def is_trt_original(subject: str) -> bool:
    return bool(SUBJECT_RE.match(subject or ""))


def is_key(key: str) -> bool:
    return str(key or "").startswith(KEY_PREFIX)


def parse_date(text: str) -> str:
    value = re.sub(r"\s+", " ", str(text or "")).strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            continue
    return ""


def parse_subject(subject: str) -> dict:
    parts = [part.strip() for part in str(subject or "").split("|")]
    description = parts[1] if len(parts) > 1 else ""
    when = parts[2] if len(parts) > 2 else ""
    return {"description": description, "date": parse_date(when), "date_text": when}


def _request_text(body: str) -> str:
    start = 0
    for pattern in REQUEST_START_RES:
        found = pattern.search(body)
        if found:
            start = found.end()
            break
    ends = [found.start() for pattern in REQUEST_END_RES for found in [pattern.search(body, start)] if found]
    end = min(ends) if ends else len(body)
    text = re.sub(r"\s+", " ", body[start:end]).strip()
    return text[:REQUEST_LIMIT]


def parse_body(body: str) -> dict:
    body = str(body or "")
    response = RESPONSE_RE.search(body)
    cpr = CPR_RE.search(body)
    return {
        "response_by": parse_date(response.group(1)) if response else "",
        "cpr": cpr.group(2).rstrip(".,;)>") if cpr else "",
        "request": _request_text(body),
    }


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")[:60] or "request"


def key_for(name: str) -> str:
    return KEY_PREFIX + slug(name)


def norm_url(url: str) -> str:
    text = str(url or "").strip()
    if not text:
        return ""
    parts = urlsplit(text)
    if not parts.scheme:
        return text.split("?")[0].split("#")[0].strip().lower()
    return ("%s://%s%s" % (parts.scheme, parts.netloc, parts.path)).rstrip("/").lower()


def sender_name(sender: str) -> str:
    return re.sub(r"\s+", " ", (sender or "").split("<")[0].replace('"', "")).strip()


def open_info(email: Email) -> dict:
    if email.entry_id:
        return {"kind": "outlook", "entry_id": email.entry_id}
    path = str(email.source_path or "")
    if path.lower().endswith(".eml"):
        return {"kind": "eml", "path": path}
    return {}


def from_email(email: Email) -> dict:
    subject = parse_subject(email.subject)
    body = parse_body(email.body_text)
    return {
        "id": key_for(subject["description"] or email.subject),
        "description": subject["description"] or email.subject,
        "subject": email.subject,
        "subject_date": subject["date"],
        "received": email.date.astimezone().isoformat(timespec="seconds"),
        "requester": sender_name(email.sender),
        "response_by": body["response_by"],
        "cpr": body["cpr"],
        "request": body["request"],
        "message_id": email.message_id,
        "open": open_info(email),
        "status": "new",
        "source": "email",
        "sk": "",
        "customer": "",
        "sheet": {},
    }


def _find(entries: dict, entry: dict) -> str:
    if entry["id"] in entries:
        return entry["id"]
    url = norm_url(entry.get("cpr"))
    if url:
        for key, other in entries.items():
            if norm_url(other.get("cpr")) == url:
                return key
    return ""


def collect(emails: list[Email], entries: dict | None) -> dict:
    result = {key: dict(value) for key, value in (entries or {}).items()}
    for email in sorted(emails or (), key=lambda item: item.date):
        if not is_trt_original(email.subject):
            continue
        entry = from_email(email)
        found = _find(result, entry)
        if not found:
            result[entry["id"]] = entry
            continue
        current = result[found]
        if current.get("status") == "dismissed":
            continue
        if current.get("source") == "sheet":
            current["source"] = "email"
        for name, value in entry.items():
            if name not in ("id", "status", "source", "sk", "customer", "sheet") and value and not current.get(name):
                current[name] = value
    return result


def sheet_summary(row: dict) -> dict:
    keys = row.get("keys") or {}
    numbers = sorted(keys.get("project_no") or ())
    summary = {name: row.get(name, "") for name in SHEET_FIELDS}
    summary["sk"] = numbers[0] if numbers else str(row.get("sk") or "")
    summary["project_no"] = numbers[0] if numbers else ""
    return summary


def presales_rows(rows: list[dict], my_initials: str = "") -> list[dict]:
    found = [row for row in rows or () if ape_sheet.is_presales(row) and row.get("tab") != ape_sheet.COMPLETED_TAB]
    return sorted(found, key=lambda row: ape_sheet._rank(row, my_initials))


def _by_url(rows: list[dict]) -> dict[str, dict]:
    found: dict[str, dict] = {}
    for row in rows:
        url = norm_url(row.get("project_page"))
        if url and url not in found:
            found[url] = row
    return found


def _row_at(rows: list[dict], link: dict) -> dict | None:
    for row in rows:
        if str(row.get("tab")) == str(link.get("tab")) and str(row.get("row")) == str(link.get("row")):
            return row
    return None


def link_sheet(entries: dict, rows: list[dict], my_initials: str = "") -> dict:
    presales = presales_rows(rows, my_initials)
    by_url = _by_url(presales)
    for entry in entries.values():
        if entry.get("status") == "dismissed":
            continue
        row = _row_at(presales, entry["link"]) if entry.get("link") else None
        if row is None:
            row = by_url.get(norm_url(entry.get("cpr")))
        if row is None:
            entry["sheet"] = {}
            continue
        summary = sheet_summary(row)
        entry["sheet"] = summary
        if summary["project_no"]:
            entry["sk"] = summary["project_no"]
        if summary["customer"]:
            entry["customer"] = summary["customer"]
    return entries


def _taken(entries: dict) -> tuple[set[str], set[str]]:
    urls, numbers = set(), set()
    for entry in entries.values():
        for url in (entry.get("cpr"), (entry.get("sheet") or {}).get("project_page")):
            if norm_url(url):
                urls.add(norm_url(url))
        if entry.get("sk"):
            numbers.add(str(entry["sk"]))
    return urls, numbers


def sheet_only(rows: list[dict], my_initials: str, entries: dict, today: date) -> dict:
    result: dict[str, dict] = {}
    urls, numbers = _taken(entries)
    for row in presales_rows(rows, my_initials):
        if not ape_sheet._has_token(row.get("ae", ""), my_initials):
            continue
        if ape_sheet.is_ongoing(row.get("so_status", "")):
            continue
        if row.get("tab") == "New" and not ape_sheet._recent(row.get("assigned", ""), today, ape_sheet.NEW_ROW_DAYS):
            continue
        summary = sheet_summary(row)
        url = norm_url(row.get("project_page"))
        if (url and url in urls) or (summary["project_no"] and summary["project_no"] in numbers):
            continue
        ident = summary["project_no"] or url or "%s%s" % (row.get("tab"), row.get("row"))
        key = KEY_PREFIX + "sheet-" + slug(ident)
        if key in entries or key in result:
            continue
        description = str(row.get("description") or row.get("customer") or "Pre-Sales row")
        result[key] = {
            "id": key,
            "description": description,
            "subject": "",
            "subject_date": "",
            "received": str(row.get("assigned") or ""),
            "requester": "",
            "response_by": "",
            "cpr": str(row.get("project_page") or ""),
            "request": "",
            "message_id": "",
            "open": {},
            "status": "new",
            "source": "sheet",
            "sk": summary["project_no"],
            "customer": summary["customer"],
            "sheet": summary,
        }
        if url:
            urls.add(url)
        if summary["project_no"]:
            numbers.add(summary["project_no"])
    return result


def refresh(emails: list[Email], entries: dict | None, sheet: dict | None, today: date) -> dict:
    result = collect(emails, entries)
    if sheet and sheet.get("ok"):
        rows = sheet.get("rows") or []
        initials = sheet.get("my_initials") or ""
        link_sheet(result, rows, initials)
        result.update(sheet_only(rows, initials, result, today))
    return result


def picker_rows(sheet: dict | None, limit: int = 60) -> list[dict]:
    if not sheet or not sheet.get("ok"):
        return []
    rows = presales_rows(sheet.get("rows") or [], sheet.get("my_initials") or "")
    seen, picked = set(), []
    for row in sorted(rows, key=lambda row: ape_sheet._date_key(row.get("assigned", ""))):
        ident = norm_url(row.get("project_page")) or "%s%s" % (row.get("tab"), row.get("row"))
        if ident in seen:
            continue
        seen.add(ident)
        picked.append(sheet_summary(row))
        if len(picked) >= limit:
            break
    return picked


def trt_root(cfg: dict) -> Path:
    return Path(cfg.get("vault") or "") / TRT_DIR


def dirs(vault: str | Path) -> list[Path]:
    root = Path(vault) / TRT_DIR
    if not notes.lp(root).is_dir():
        return []
    try:
        entries = sorted(notes.lp(root).iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return []
    return [root / entry.name for entry in entries if entry.is_dir() and not entry.name.startswith(".")]


def project_for(folder: str | Path) -> Project:
    folder = Path(folder)
    note = matcher.select_note(folder)
    data: dict = {}
    if note:
        try:
            data = notes.split_frontmatter(notes.read_text(note)[0])[0]
        except OSError:
            data = {}
    return Project(
        folder=str(folder),
        name=folder.name,
        note_path=note,
        customer=str(data.get("customer") or ""),
        stage=STAGE,
        assigned=str(data.get("received") or "")[:10],
        hub_key=key_for(folder.name),
    )


def note_text(entry: dict, today: date, task_ids: tuple[str, str]) -> str:
    from .hub import tasks as tasks_mod

    data = {
        "trt": True,
        "description": entry.get("description") or "",
        "customer": entry.get("customer") or "",
        "sk": str(entry.get("sk") or ""),
        "cpr": entry.get("cpr") or "",
        "requester": entry.get("requester") or "",
        "response_by": entry.get("response_by") or "",
        "received": str(entry.get("received") or "")[:10],
        "stage": STAGE,
    }
    body = "\n**Request:** %s\n" % (entry.get("request") or "")
    try:
        due = date.fromisoformat(str(entry.get("response_by") or ""))
    except ValueError:
        due = None
    lines = [
        tasks_mod.manual_line("Review CPR", today, task_ids[0]),
        tasks_mod.manual_line("Send TRT response", due, task_ids[1]),
    ]
    return tasks_mod.insert_manual(notes.dump_frontmatter(data) + body, lines)


def save_email(entry: dict, folder: Path) -> str:
    entry_id = str((entry.get("open") or {}).get("entry_id") or "")
    if not entry_id:
        return ""
    target = folder / (matcher.sanitize_name(entry.get("subject") or entry.get("description") or "TRT") + ".msg")
    if notes.lp(target).exists():
        return str(target)
    try:
        from .sources import outlook_com

        outlook_com.save_item(entry_id, str(notes.lp(target)))
    except Exception:
        return ""
    return str(target) if notes.lp(target).exists() else ""


def track(cfg: dict, entry: dict, today: date | None = None, save_msg: bool = True) -> dict:
    from .hub import tasks as tasks_mod

    today = today or date.today()
    vault = Path(cfg.get("vault") or "")
    if not notes.lp(vault).is_dir():
        raise ValueError("the vault is not reachable")
    name = matcher.sanitize_name(entry.get("description") or entry.get("id") or "TRT")
    folder = vault / TRT_DIR / name
    notes.lp(folder).mkdir(parents=True, exist_ok=True)
    note_path = matcher.select_note(folder)
    created = False
    if not note_path:
        note_path = str(folder / (name + ".md"))
        text = note_text(entry, today, (tasks_mod.new_manual_id(), tasks_mod.new_manual_id()))
        with open(notes.lp(note_path), "x", encoding="utf-8", newline="\r\n") as fh:
            fh.write(text)
        created = True
    msg = save_email(entry, folder) if save_msg else ""
    entry["status"] = "tracked"
    entry["folder"] = matcher.relative_folder(vault, folder)
    entry["key"] = key_for(name)
    return {"folder": str(folder), "note_path": note_path, "created": created, "msg": msg, "key": entry["key"]}


def fill_notes(cfg: dict, entries: dict) -> list[str]:
    vault = Path(cfg.get("vault") or "")
    changed = []
    for entry in entries.values():
        if entry.get("status") != "tracked" or not entry.get("folder"):
            continue
        note = matcher.select_note(vault / entry["folder"])
        if not note:
            continue
        values = {"sk": str(entry.get("sk") or ""), "customer": entry.get("customer") or ""}

        def mutate(data: dict, values=values) -> None:
            for name, value in values.items():
                if value and not data.get(name):
                    data[name] = value

        try:
            if notes.set_frontmatter(note, mutate)[0]:
                changed.append(note)
        except OSError:
            continue
    return changed


def annotate_snapshot(snapshot: dict, entries: dict) -> None:
    by_key = {entry.get("key"): entry for entry in entries.values() if entry.get("key")}
    for row in snapshot.get("projects") or []:
        if not is_key(row.get("key")):
            continue
        entry = by_key.get(row.get("key")) or {}
        row["trt"] = True
        row["stage"] = STAGE
        row["sheet"] = dict(entry.get("sheet") or {})
        row["sheet_mismatch"] = False
        row["cpr"] = row.get("cpr") or entry.get("cpr") or ""
        row["trt_entry"] = entry.get("id") or ""
        if entry.get("sk") and not row.get("sk"):
            row["sk"] = entry["sk"]
        if entry.get("customer") and not row.get("customer"):
            row["customer"] = entry["customer"]
