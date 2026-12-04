from __future__ import annotations

import hashlib
import os
import re
import secrets
import shutil
from datetime import datetime
from pathlib import Path

from . import notes

DEFAULT_ROOT = r"\\reno-ns15\Company_Drive\APE_AE\APE PART COMPLIANCE FORMS"
CUSTOM_DIR = "Custom Parts"
STANDARD_DIR = "Standard Parts"
HISTORY_DIR = "Previous Versions"
SUFFIX = ".docx"
NAME_RE = re.compile(r"complian", re.I)
PLACEHOLDER_RE = re.compile(r"020X{2,}|placeholder", re.I)
NOT_PART_RE = re.compile(r"(?:SO|QTE?|RMA|PRJ)[\s_-]*\d+")
VERSION_TEXT_RE = re.compile(r"(?:[\s_-]*[vV]\d+(?:\.\d+)+|[\s_-]+\d+\.\d+\.\d+)")
VERSION_RE = re.compile(r"(?:[vV]|(?<=[\s_-]))(\d+(?:\.\d+)+)")
PART_RE = re.compile(r"(?<![\d.])(\d{5,8})(?![\d.])")
CUSTOM_RE = re.compile(r"^020\d{4}$")
COPY_TAIL_RE = re.compile(r"(?:\s*-\s*copy|\s*\(\d+\)|\s*\(\d{4}-\d{2}-\d{2}(?: \d+)?\))+$", re.I)
DATE_TAIL_RE = re.compile(r"\s*\((\d{4}-\d{2}-\d{2})(?: \d+)?\)$")
SKIP_DIRS = {"_reassigned", "_archive", ".obsidian", ".git"}
PART_NUMBER_RE = re.compile(r"\s*(020\d{4})(?:\s*-\s*(\d{3})(?!\d))?")
PART_FORM_RE = re.compile(r"(?<!\d)(020\d{4})(?!\d)((?:\s*[-_&]\s*-?\s*\d{3}(?!\d))*)")
DASH_RE = re.compile(r"(?<!\d)(\d{3})(?!\d)")
SUBJECT_PART_RE = re.compile(r"(?<!\d)(020\d{4})(?:-(\d{3}))?(?!\d)")
DUP_TAIL_RE = re.compile(r"(?:\s*-\s*copy|\s*\(\d+\))+$", re.I)
FORM_LABELS = ("Same part and dash number", "Part number only", "Other dash number")


def targets(cfg: dict) -> dict[str, Path]:
    conf = cfg.get("compliance_forms") or {}
    root = Path(os.path.expandvars(str(conf.get("root") or DEFAULT_ROOT)))
    return {
        "custom": Path(os.path.expandvars(str(conf.get("custom") or root / CUSTOM_DIR))),
        "standard": Path(os.path.expandvars(str(conf.get("standard") or root / STANDARD_DIR))),
    }


def enabled(cfg: dict) -> bool:
    return (cfg.get("compliance_forms") or {}).get("enabled", True) is not False


def is_sheet_name(name: str) -> bool:
    return (
        name.lower().endswith(SUFFIX)
        and not name.startswith("~$")
        and bool(NAME_RE.search(name))
        and not PLACEHOLDER_RE.search(name)
    )


def part_numbers(name: str) -> list[str]:
    stem = Path(name).stem
    stem = NOT_PART_RE.sub(" ", stem)
    stem = VERSION_TEXT_RE.sub(" ", stem)
    stem = DATE_TAIL_RE.sub(" ", stem)
    return PART_RE.findall(stem)


def kind_of(name: str) -> str:
    numbers = part_numbers(name)
    if not numbers:
        return ""
    return "custom" if any(CUSTOM_RE.match(number) for number in numbers) else "standard"


def family(name: str) -> str:
    stem = Path(name).stem.replace("\u200b", "")
    stem = COPY_TAIL_RE.sub("", stem)
    stem = VERSION_TEXT_RE.sub("", stem)
    stem = COPY_TAIL_RE.sub("", stem)
    return re.sub(r"[\s_]+", " ", stem).strip().lower()


def version(name: str) -> tuple[int, ...]:
    stem = COPY_TAIL_RE.sub("", Path(name).stem)
    found = VERSION_RE.findall(stem)
    if not found:
        return (0,)
    return tuple(int(part) for part in found[-1].split("."))


def find_sheets(folder: str | Path) -> list[Path]:
    root = notes.lp(folder)
    found: list[Path] = []
    if not root.is_dir():
        return found
    for current, dirs, files in os.walk(root):
        dirs[:] = [name for name in dirs if name.lower() not in SKIP_DIRS and not name.startswith(".")]
        base = Path(folder) / os.path.relpath(current, root)
        found.extend(Path(os.path.normpath(base / name)) for name in files if is_sheet_name(name))
    return sorted(found, key=lambda path: str(path).lower())


def _md5(path: Path) -> str:
    digest = hashlib.md5()
    with open(notes.lp(path), "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _stamp(mtime: float) -> str:
    return datetime.fromtimestamp(mtime).strftime("%Y-%m-%d")


class Library:
    def __init__(self, cfg: dict):
        self.dirs = targets(cfg)
        self.entries: dict[str, list[dict]] = {}
        self.names: dict[Path, set[str]] = {}
        self.errors: dict[str, str] = {}
        for kind, root in self.dirs.items():
            self.entries[kind] = []
            for where, folder in (("main", root), ("history", root / HISTORY_DIR)):
                self.names[folder] = set()
                try:
                    listing = list(os.scandir(notes.lp(folder))) if notes.lp(folder).is_dir() else None
                except OSError as exc:
                    listing = None
                    self.errors[kind] = str(exc)
                if listing is None:
                    if where == "main" and kind not in self.errors:
                        self.errors[kind] = "folder not reachable: %s" % root
                    continue
                for item in listing:
                    if not item.is_file():
                        continue
                    self.names[folder].add(item.name.lower())
                    if not item.name.lower().endswith(SUFFIX) or item.name.startswith("~$"):
                        continue
                    stat = item.stat()
                    self.entries[kind].append(self._entry(folder / item.name, where, stat.st_size, stat.st_mtime))

    @staticmethod
    def _entry(path: Path, where: str, size: int, mtime: float, content: Path | None = None) -> dict:
        return {
            "path": path, "where": where, "size": size, "mtime": mtime, "family": family(path.name),
            "version": version(path.name), "content": content or path, "md5": "",
        }

    def reachable(self, kind: str) -> bool:
        return kind not in self.errors

    def _hash(self, entry: dict) -> str:
        if not entry["md5"]:
            entry["md5"] = _md5(entry["content"])
        return entry["md5"]

    def _free(self, folder: Path, name: str) -> Path:
        taken = self.names.setdefault(folder, set())
        if name.lower() not in taken:
            return folder / name
        stem, suffix = Path(name).stem, Path(name).suffix
        count = 2
        while ("%s %d%s" % (stem, count, suffix)).lower() in taken:
            count += 1
        return folder / ("%s %d%s" % (stem, count, suffix))

    def _history_name(self, kind: str, name: str, mtime: float) -> Path:
        stem = DATE_TAIL_RE.sub("", Path(name).stem)
        return self._free(self.dirs[kind] / HISTORY_DIR, "%s (%s)%s" % (stem, _stamp(mtime), Path(name).suffix))

    def plan(self, source: str | Path) -> dict:
        source = Path(source)
        action = {"source": str(source), "name": source.name, "kind": kind_of(source.name), "action": "", "target": "", "moves": [], "why": ""}
        kind = action["kind"]
        if not kind:
            action.update(action="no_number", why="no part number in the file name; file it by hand")
            return action
        if not self.reachable(kind):
            action.update(action="unreachable", why=self.errors[kind])
            return action
        try:
            stat = notes.lp(source).stat()
        except OSError as exc:
            action.update(action="failed", why=str(exc))
            return action
        mine = self._entry(source, "source", stat.st_size, stat.st_mtime)
        same = [entry for entry in self.entries[kind] if entry["family"] == mine["family"]]
        try:
            for entry in same:
                if entry["size"] == mine["size"] and self._hash(entry) == self._hash(mine):
                    action.update(action="present", target=str(entry["path"]), why="already in %s" % ("Previous Versions" if entry["where"] == "history" else "the main folder"))
                    return action
        except OSError as exc:
            action.update(action="failed", why=str(exc))
            return action
        defaults = sorted((entry for entry in same if entry["where"] == "main"), key=lambda e: (e["version"], e["mtime"]))
        best = defaults[-1] if defaults else None
        action.update(size=mine["size"], mtime=mine["mtime"], version=mine["version"])
        if best is None:
            target = self._free(self.dirs[kind], source.name)
            action.update(action="copy", target=str(target), why="new sheet")
        elif (mine["version"], mine["mtime"]) > (best["version"], best["mtime"]):
            moves = []
            for entry in defaults:
                moves.append({"from": str(entry["path"]), "to": str(self._history_name(kind, entry["path"].name, entry["mtime"]))})
                self.names[self.dirs[kind]].discard(entry["path"].name.lower())
                self.names[self.dirs[kind] / HISTORY_DIR].add(Path(moves[-1]["to"]).name.lower())
            target = self._free(self.dirs[kind], source.name)
            action.update(action="replace", target=str(target), moves=moves, why="newer than %s, which moves to Previous Versions" % best["path"].name)
        else:
            target = self._history_name(kind, source.name, mine["mtime"])
            action.update(action="history", target=str(target), why="%s in the main folder is %s" % (best["path"].name, "a newer version" if best["version"] > mine["version"] else "newer"))
        self._commit(kind, action, mine)
        return action

    def _commit(self, kind: str, action: dict, mine: dict) -> None:
        moved = {move["from"]: move["to"] for move in action["moves"]}
        for entry in self.entries[kind]:
            if str(entry["path"]) in moved:
                entry["path"] = Path(moved[str(entry["path"])])
                entry["where"] = "history"
        target = Path(action["target"])
        self.names.setdefault(target.parent, set()).add(target.name.lower())
        where = "history" if action["action"] == "history" else "main"
        added = self._entry(target, where, mine["size"], mine["mtime"], content=mine["content"])
        added["md5"] = mine["md5"]
        self.entries[kind].append(added)


def execute(action: dict) -> dict:
    if action.get("action") not in ("copy", "replace", "history"):
        return action
    try:
        for move in action.get("moves") or []:
            notes.lp(Path(move["to"]).parent).mkdir(parents=True, exist_ok=True)
            if notes.lp(move["to"]).exists():
                raise OSError("%s already exists" % move["to"])
            shutil.move(str(notes.lp(move["from"])), str(notes.lp(move["to"])))
        target = notes.lp(action["target"])
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            raise OSError("%s already exists" % action["target"])
        shutil.copy2(str(notes.lp(action["source"])), str(target))
        action["done"] = True
    except OSError as exc:
        action["done"] = False
        action["error"] = str(exc)
    return action


def plan_folders(
    cfg: dict, folders: list[tuple[str, str | Path]], library: Library | None = None, only: set[str] | None = None
) -> list[dict]:
    library = library or Library(cfg)
    sheets = []
    for label, folder in folders:
        for path in find_sheets(folder):
            if only is not None and str(path) not in only:
                continue
            try:
                mtime = notes.lp(path).stat().st_mtime
            except OSError:
                mtime = 0.0
            sheets.append((label, path, mtime))
    sheets.sort(key=lambda item: (version(item[1].name), item[2]))
    actions = []
    for label, path, _mtime in sheets:
        action = library.plan(path)
        action["project"] = label
        actions.append(action)
    return actions


def run(cfg: dict, folders: list[tuple[str, str | Path]], only: set[str] | None = None) -> dict:
    actions = [execute(action) for action in plan_folders(cfg, folders, only=only)]
    return summarize(actions)


def summarize(actions: list[dict]) -> dict:
    summary = {"copied": 0, "replaced": 0, "history": 0, "present": 0, "no_number": [], "failed": [], "unreachable": False}
    for action in actions:
        kind = action.get("action")
        if kind in ("copy", "replace", "history") and not action.get("done"):
            summary["failed"].append("%s: %s" % (action["name"], action.get("error") or "not copied"))
        elif kind == "copy":
            summary["copied"] += 1
        elif kind == "replace":
            summary["replaced"] += 1
        elif kind == "history":
            summary["history"] += 1
        elif kind == "present":
            summary["present"] += 1
        elif kind == "no_number":
            summary["no_number"].append(action["name"])
        elif kind == "unreachable":
            summary["unreachable"] = True
            summary["failed"].append("%s: %s" % (action["name"], action.get("why")))
        elif kind == "failed":
            summary["failed"].append("%s: %s" % (action["name"], action.get("why")))
    summary["at"] = datetime.now().isoformat(timespec="seconds")
    return summary


def message(summary: dict) -> str:
    parts = []
    if summary.get("copied") or summary.get("replaced"):
        parts.append("%d compliance page%s copied" % (summary["copied"] + summary["replaced"], "" if summary["copied"] + summary["replaced"] == 1 else "s"))
    if summary.get("history"):
        parts.append("%d kept in Previous Versions" % summary["history"])
    if summary.get("present"):
        parts.append("%d already there" % summary["present"])
    if summary.get("no_number"):
        parts.append("no part number (file by hand): %s" % ", ".join(summary["no_number"]))
    if summary.get("failed"):
        parts.append("not copied: %s" % "; ".join(summary["failed"][:5]))
    return "; ".join(parts) or "no compliance pages found"


def split_part(number: str) -> tuple[str, str]:
    """'0207852-001' -> ('0207852', '001'); '0207777' -> ('0207777', ''); not a 020 part -> ('', '')."""
    match = PART_NUMBER_RE.match(str(number or ""))
    return (match.group(1), match.group(2) or "") if match else ("", "")


def subject_parts(subject: str) -> list[str]:
    """020 parts in an assignment subject's part field: 'Project Assignment - GSK | SO-1 | 0206618, 0207840 | x | L1R'
    -> ['0206618', '0207840']. Subjects not in the assignment layout give nothing."""
    fields = str(subject or "").split("|")
    if len(fields) < 4:
        return []
    return [base + ("-" + dash if dash else "") for base, dash in SUBJECT_PART_RE.findall(fields[2])]


def repeat_parts(subjects, extra=()) -> list[str]:
    """The project's repeat parts: 020s from assignment subjects, then any added by hand, without duplicates."""
    found: list[str] = []
    for part in [p for subject in subjects or () for p in subject_parts(subject)] + [str(p) for p in extra or ()]:
        base, dash = split_part(part)
        number = base + ("-" + dash if dash else "") if base else ""
        if number and number not in found:
            found.append(number)
    return found


def form_parts(name: str) -> dict[str, set[str]]:
    """020 numbers in a form name with their dash numbers: 'APE Part 0207536-001_002_003 Compliance' ->
    {'0207536': {'001', '002', '003'}}; 'APE Part 0207353 Compliance' -> {'0207353': set()}."""
    stem = VERSION_TEXT_RE.sub(" ", COPY_TAIL_RE.sub("", Path(name).stem))
    found: dict[str, set[str]] = {}
    for base, tail in PART_FORM_RE.findall(stem):
        found.setdefault(base, set()).update(DASH_RE.findall(tail))
    return found


def part_form_rank(part: str, name: str) -> int | None:
    """0 same part and dash number, 1 the form has the part number only, 2 another dash number; None if not this part."""
    base, dash = split_part(part)
    dashes = form_parts(name).get(base) if base else None
    if dashes is None:
        return None
    if not dashes:
        return 0 if not dash else 1
    return 0 if dash in dashes else 2


def _part_form_entries(folder: Path, part: str, history: bool) -> list[dict]:
    try:
        listing = list(os.scandir(notes.lp(folder))) if notes.lp(folder).is_dir() else []
    except OSError:
        listing = []
    found = []
    for item in listing:
        name = item.name
        if not item.is_file() or not is_sheet_name(name) or (DUP_TAIL_RE if history else COPY_TAIL_RE).search(Path(name).stem):
            continue
        rank = part_form_rank(part, name)
        if rank is None:
            continue
        label = FORM_LABELS[rank] if rank or split_part(part)[1] else "Same part number"
        found.append({
            "name": name, "file": "%s/%s" % (HISTORY_DIR, name) if history else name, "where": "history" if history else "main",
            "rank": rank, "label": label, "version": version(name), "mtime": item.stat().st_mtime, "older": history,
        })
    return found


def find_part_forms(cfg: dict, part: str) -> list[dict]:
    """Saved Custom Parts forms for one 020 part: the newest version of each form first (best match first), then the
    older options - older versions in the main folder and everything in Previous Versions. Copies ('- Copy', '(2)')
    are left out."""
    folder = targets(cfg)["custom"]
    if not notes.lp(folder).is_dir():
        raise FileNotFoundError("Custom Parts folder not reachable: %s" % folder)
    main = _part_form_entries(folder, part, False)
    best: dict[str, dict] = {}
    for entry in main:
        key = family(entry["name"])
        if key not in best or (entry["version"], entry["mtime"]) > (best[key]["version"], best[key]["mtime"]):
            best[key] = entry
    newest = {id(entry) for entry in best.values()}
    for entry in main:
        if id(entry) not in newest:
            entry["older"] = True
            entry["label"] += " \u00b7 older version"
    history = _part_form_entries(folder / HISTORY_DIR, part, True)
    for entry in history:
        entry["label"] += " \u00b7 Previous Versions"
    forms = sorted(main + history, key=lambda e: (e["older"], e["rank"], tuple(-v for v in e["version"]), -e["mtime"]))
    return [
        dict(e, version=".".join(str(v) for v in e["version"]) if e["version"] != (0,) else "",
             modified=datetime.fromtimestamp(e["mtime"]).strftime("%Y-%m-%d"))
        for e in forms
    ]


def forms_in_folder(part: str, names) -> list[str]:
    """Compliance forms among a project folder's file names that are for this part (same dash number or part only)."""
    return sorted(name for name in names or () if is_sheet_name(name) and part_form_rank(part, name) in (0, 1))


def copy_part_form(cfg: dict, name: str, folder: str | Path) -> tuple[Path, bool]:
    """Copy one saved Custom Parts form ('name' or 'Previous Versions/name') into a project folder under its own
    name. Never overwrites."""
    parts = [part for part in re.split(r"[\\/]", str(name or ""))]
    sub = parts[0] if len(parts) == 2 and parts[0].lower() == HISTORY_DIR.lower() else ""
    name = parts[-1]
    if len(parts) > (2 if sub else 1) or not name or name in (".", "..") or not is_sheet_name(name):
        raise ValueError("not a compliance form: %s" % "/".join(parts))
    source = targets(cfg)["custom"] / (HISTORY_DIR if sub else "") / name
    if not notes.lp(source).is_file():
        raise FileNotFoundError("form not found in Custom Parts: %s" % name)
    folder = Path(folder)
    if not notes.lp(folder).is_dir():
        raise FileNotFoundError("project folder not found: %s" % folder)
    target = folder / name
    if notes.lp(target).exists():
        return target, False
    tmp = folder / ("%s.%s.tmp" % (name, secrets.token_hex(4)))
    try:
        shutil.copy2(notes.lp(source), notes.lp(tmp))
        try:
            os.link(notes.lp(tmp), notes.lp(target))
        except FileExistsError:
            return target, False
        except OSError:
            if notes.lp(target).exists():
                return target, False
            os.replace(notes.lp(tmp), notes.lp(target))
    finally:
        if notes.lp(tmp).exists():
            os.remove(notes.lp(tmp))
    return target, True
