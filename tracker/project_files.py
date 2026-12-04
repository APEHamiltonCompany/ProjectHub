"""Template files copied into project folders (TimeEstimates, parts request, test matrix, ...).

Config (see config.example.yaml):

    templates_root: R:/APE_AE/TEMPLATES
    project_files:
      files:
        - {id: time_estimate, label: TimeEstimates, source: "Time Estimate/TimeEstimates*.xlsx",
           name: "TimeEstimates {ident}"}
        - {id: test_matrix_l1, group: test_matrix, label: L1Carrier, source: ..., name: ...}
      groups:
        test_matrix: {label: Test matrix, none_allowed: true}

Files without a group are always copied when a project is created. For each group a person
picks one file (or "None" when none_allowed); the pick is stored in the project note's
frontmatter under the group id, as the file's label.
"""
from __future__ import annotations

import fnmatch
import os
import re
import shutil
import secrets
from pathlib import Path

from . import docx_fill, matcher, notes, project_context, rules

NONE = "none"
NONE_LABEL = "None"
TOKEN_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
VERSION_RE = re.compile(r"[vV](\d+(?:\.\d+)*)")
DUPLICATE_RE = re.compile(r"\s\(\d+\)$")
TOKEN_NAMES = {
    "ident": "SO/QTE number",
    "so": "SO number",
    "qte": "QTE number",
    "project_no": "project number",
    "part_number": "020 part number",
}
DEFAULT_MATCH = {
    "time_estimate": ["Time*Estimate*.xls*"],
    "parts_request": ["Parts*Request*.xls*"],
    "test_matrix_l1": ["*Test*Matrix*L1*.ppt*"],
    "test_matrix_l2l3": ["*Test*Matrix*L2L3*.ppt*"],
    "compliance": ["APE Custom*Compliance*.doc*"],
    "apps_plan": ["Apps*Plan*.doc*", "Applications Development Plan*.doc*"],
}
PLACEHOLDER_RE = re.compile(r"\[|SO#|020X{3,}|X{4,}", re.IGNORECASE)
DIGITS_RE = re.compile(r"\d{5,}")


def _match_patterns(entry: dict, item_id: str) -> list[str]:
    if "match" not in entry:
        return list(DEFAULT_MATCH.get(item_id, []))
    raw = entry.get("match")
    values = [raw] if isinstance(raw, str) else raw if isinstance(raw, list) else []
    return [str(value).strip() for value in values if str(value or "").strip()]


def templates_root(cfg: dict) -> Path:
    return Path(os.path.expandvars(str(cfg.get("templates_root") or "")))


def specs(cfg: dict) -> tuple[list[dict], dict[str, dict]]:
    """(file items, groups). Without project_files, falls back to time_estimate_template."""
    raw = cfg.get("project_files")
    if not isinstance(raw, dict):
        legacy = str(cfg.get("time_estimate_template") or "").strip()
        if not legacy:
            return [], {}
        item = {"id": "time_estimate", "label": "TimeEstimates", "source": legacy, "name": "TimeEstimates {ident}", "group": "", "per_part": False, "part_name": "", "fill": {}, "match": list(DEFAULT_MATCH["time_estimate"])}
        return [item], {}
    items = []
    seen = set()
    for entry in raw.get("files") or []:
        if not isinstance(entry, dict):
            continue
        item_id = str(entry.get("id") or "").strip()
        if not item_id or item_id in seen or not str(entry.get("source") or "").strip():
            continue
        seen.add(item_id)
        items.append(
            {
                "id": item_id,
                "label": str(entry.get("label") or item_id),
                "source": str(entry.get("source")).strip(),
                "name": str(entry.get("name") or "").strip(),
                "group": str(entry.get("group") or "").strip(),
                "per_part": bool(entry.get("per_part", False)),
                "part_name": str(entry.get("part_name") or "").strip(),
                "fill": entry.get("fill") if isinstance(entry.get("fill"), dict) else {},
                "match": _match_patterns(entry, item_id),
                "levels": [str(level).strip().upper() for level in entry.get("levels") or [] if str(level).strip()],
            }
        )
    groups: dict[str, dict] = {}
    for group_id, entry in (raw.get("groups") or {}).items():
        entry = entry if isinstance(entry, dict) else {}
        options = [item for item in items if item["group"] == str(group_id)]
        if options:
            groups[str(group_id)] = {
                "id": str(group_id),
                "label": str(entry.get("label") or group_id),
                "none_allowed": bool(entry.get("none_allowed", False)),
                "default": str(entry.get("default") or "").strip(),
                "repeat": str(entry.get("repeat") or "").strip(),
                "options": options,
            }
    for item in items:
        if item["group"] and item["group"] not in groups:
            groups[item["group"]] = {
                "id": item["group"],
                "label": item["group"].replace("_", " ").capitalize(),
                "none_allowed": False,
                "default": "",
                "repeat": "",
                "options": [option for option in items if option["group"] == item["group"]],
            }
    return items, groups


def item_by_id(cfg: dict, item_id: str) -> dict | None:
    items, _groups = specs(cfg)
    return next((item for item in items if item["id"] == str(item_id or "").strip()), None)


def group_by_id(cfg: dict, group_id: str) -> dict | None:
    return specs(cfg)[1].get(str(group_id or "").strip())


def tokens_for(customer: str = "", so=None, qte=None, project_no: str = "") -> dict:
    so = [str(item) for item in so or [] if item]
    qte = [str(item) for item in qte or [] if item]
    project_no = str(project_no or "")
    return {
        "ident": so[0] if so else qte[0] if qte else project_no,
        "so": so[0] if so else "",
        "qte": qte[0] if qte else "",
        "project_no": project_no,
        "customer": str(customer or ""),
    }


def _source_pattern(cfg: dict, item: dict) -> Path:
    path = Path(os.path.expandvars(item["source"]))
    return path if path.is_absolute() else templates_root(cfg) / path


def _suffix(item: dict) -> str:
    suffix = Path(item["source"]).suffix
    return "" if any(ch in suffix for ch in "*?[") else suffix


def dest_name(item: dict, tokens: dict) -> str:
    """File name of the copy; raises ValueError when the project lacks a needed number."""

    def replace(match):
        value = str(tokens.get(match.group(1)) or "").strip()
        if not value:
            raise ValueError("this project has no %s" % TOKEN_NAMES.get(match.group(1), match.group(1)))
        return value

    pattern = item["name"] or Path(item["source"]).stem
    name = matcher.sanitize_name(TOKEN_RE.sub(replace, pattern)).strip(" .")
    if not name:
        raise ValueError("empty file name for %s" % item["label"])
    suffix = _suffix(item)
    if suffix and not name.lower().endswith(suffix.lower()):
        name += suffix
    return name


def _version(stem: str) -> tuple[int, ...]:
    found = VERSION_RE.findall(stem)
    return tuple(int(part) for part in found[-1].split(".")) if found else ()


def find_source(cfg: dict, item: dict) -> Path:
    """Newest template matching the item's source pattern; skips Office lock files and "(1)" copies."""
    pattern = _source_pattern(cfg, item)
    folder = pattern.parent
    try:
        entries = list(notes.lp(folder).iterdir())
    except OSError:
        raise FileNotFoundError("template folder not found: %s" % folder)
    candidates = []
    for entry in entries:
        name = entry.name
        if name.startswith("~$") or not fnmatch.fnmatch(name.lower(), pattern.name.lower()):
            continue
        if DUPLICATE_RE.search(Path(name).stem) or not notes.lp(folder / name).is_file():
            continue
        candidates.append(folder / name)
    if not candidates:
        raise FileNotFoundError("no template matching %s" % pattern)
    return max(candidates, key=lambda p: (_version(p.stem), notes.lp(p).stat().st_mtime))


def find_existing(folder: Path, name: str) -> Path | None:
    target = Path(folder) / name
    if notes.lp(target).is_file():
        return target
    try:
        for entry in notes.lp(folder).iterdir():
            if entry.name.lower() == name.lower() and entry.is_file():
                return Path(folder) / entry.name
    except OSError:
        pass
    return None


def is_placeholder(name: str) -> bool:
    return bool(PLACEHOLDER_RE.search(Path(name).stem))


def number_keys(numbers) -> set[str]:
    return {digits for value in numbers or [] for digits in DIGITS_RE.findall(str(value))}


def folder_names(folder: str | Path) -> list[str]:
    if not str(folder or ""):
        return []
    try:
        entries = list(notes.lp(folder).iterdir())
    except OSError:
        return []
    return [
        entry.name
        for entry in entries
        if not entry.name.startswith("~$") and not entry.name.endswith(".tmp") and entry.is_file()
    ]


def linked_name(frontmatter: dict | None, key: str) -> str:
    links = (frontmatter or {}).get("files") if isinstance(frontmatter, dict) else None
    return str(links.get(key) or "").strip() if isinstance(links, dict) else ""


def own_names(item: dict, tokens: dict | None, frontmatter: dict | None) -> set[str]:
    """Lower-cased names the hub itself would give this item's copies."""
    names = set()
    try:
        names.add(dest_name(item, tokens or {}).lower())
    except ValueError:
        pass
    if item.get("per_part"):
        for part in custom_parts(frontmatter):
            try:
                names.add(part_dest_name(item, tokens or {}, part).lower())
            except ValueError:
                continue
    return names


def find_matches(
    cfg: dict, item: dict, folder: str | Path, tokens: dict | None = None, numbers=(), frontmatter: dict | None = None, names=None
) -> list[str]:
    """Names of files in folder that are this item: the hub's own names or a match pattern, best first."""
    if not str(folder or ""):
        return []
    names = folder_names(folder) if names is None else names
    own = own_names(item, tokens, frontmatter)
    patterns = [pattern.lower() for pattern in item.get("match") or []]
    found = [
        name for name in names if name.lower() in own or any(fnmatch.fnmatch(name.lower(), pattern) for pattern in patterns)
    ]
    keys = number_keys(numbers)

    def rank(name: str):
        try:
            mtime = notes.lp(Path(folder) / name).stat().st_mtime
        except OSError:
            mtime = 0.0
        named = name.lower() in own or any(key in name for key in keys)
        return (named, not is_placeholder(name), _version(Path(name).stem), mtime)

    return sorted(found, key=rank, reverse=True)


def group_matches(
    cfg: dict, group: dict, folder: str | Path, tokens: dict | None = None, numbers=(), frontmatter: dict | None = None, first: str = ""
) -> list[tuple[dict, str]]:
    """(item, file name) for every option of a group found in folder; the option `first` leads."""
    names = folder_names(folder)
    options = sorted(group["options"], key=lambda option: option["id"] != first)
    found, seen = [], set()
    for option in options:
        for name in find_matches(cfg, option, folder, tokens, numbers, frontmatter, names):
            if name.lower() not in seen:
                seen.add(name.lower())
                found.append((option, name))
    return found


def infer_choice(found: list[tuple[dict, str]]) -> str:
    ids = {item["id"] for item, _name in found}
    return ids.pop() if len(ids) == 1 else ""


def ensure_file(cfg: dict, item: dict, folder: str | Path, tokens: dict) -> tuple[Path, bool]:
    """Path of the item's copy in folder, copying it from the template if missing. Never overwrites."""
    folder = Path(folder)
    if not notes.lp(folder).is_dir():
        raise FileNotFoundError("project folder not found: %s" % folder)
    name = dest_name(item, tokens)
    existing = find_existing(folder, name)
    if existing is not None:
        return existing, False
    source = find_source(cfg, item)
    target = folder / name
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


def custom_parts(frontmatter: dict | None) -> list[dict]:
    """020 parts from the note's custom_parts, de-duplicated by part number, in note order."""
    data = frontmatter if isinstance(frontmatter, dict) else {}
    parts: list[dict] = []
    seen: set[str] = set()
    for entry in data.get("custom_parts") or []:
        if not isinstance(entry, dict):
            continue
        number = str(entry.get("part_number") or "").strip()
        if not number or not project_context.is_custom_part_number(number):
            continue
        key = project_context.normalize_pn(number)
        if key in seen:
            continue
        seen.add(key)
        parts.append({"part_number": number, "name": str(entry.get("name") or "").strip()})
    return parts


def part_tokens(tokens: dict, part: dict) -> dict:
    values = dict(tokens or {})
    values["part_number"] = str((part or {}).get("part_number") or "").strip()
    values["part_description"] = str((part or {}).get("name") or "").strip()
    return values


def part_dest_name(item: dict, tokens: dict, part: dict) -> str:
    pattern = item.get("part_name") or item["name"]
    return dest_name(dict(item, name=pattern), part_tokens(tokens, part))


def ensure_part_file(cfg: dict, item: dict, folder: str | Path, tokens: dict, part: dict) -> tuple[Path, bool]:
    """Path of one 020 part's copy, filled from the part before it is linked into place. Never overwrites."""
    folder = Path(folder)
    if not notes.lp(folder).is_dir():
        raise FileNotFoundError("project folder not found: %s" % folder)
    name = part_dest_name(item, tokens, part)
    existing = find_existing(folder, name)
    if existing is not None:
        return existing, False
    source = find_source(cfg, item)
    target = folder / name
    tmp = folder / ("%s.%s.tmp" % (name, secrets.token_hex(4)))
    try:
        shutil.copy2(notes.lp(source), notes.lp(tmp))
        labels = item.get("fill") or {}
        fields = []
        number = str((part or {}).get("part_number") or "").strip()
        description = str((part or {}).get("name") or "").strip()
        if labels.get("part_number"):
            fields.append(("part_number", str(labels["part_number"]), number))
        if labels.get("description") and description:
            fields.append(("description", str(labels["description"]), description))
        if fields:
            docx_fill.fill(tmp, fields)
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


def validate_choices(cfg: dict, choices: dict | None) -> tuple[dict[str, str], list[str]]:
    """Normalise {group: item id | label | "none"}; every group must be answered."""
    _items, groups = specs(cfg)
    choices = choices if isinstance(choices, dict) else {}
    picked: dict[str, str] = {}
    errors: list[str] = []
    for group_id, group in groups.items():
        value = resolve_option(group, choices.get(group_id))
        if value is None:
            errors.append("Choose a %s" % group["label"].lower())
        elif value == NONE and not group["none_allowed"]:
            errors.append("A %s is required" % group["label"].lower())
        else:
            picked[group_id] = value
    return picked, errors


def resolve_option(group: dict, value) -> str | None:
    """item id for a group option given an id or label, NONE, or None if unset/unknown."""
    text = str(value or "").strip().lower()
    if not text:
        return None
    if text == NONE:
        return NONE
    for option in group["options"]:
        if text in (option["id"].lower(), option["label"].lower()):
            return option["id"]
    return None


def selected_items(cfg: dict, choices: dict[str, str] | None) -> list[dict]:
    items, groups = specs(cfg)
    chosen = set((choices or {}).values())
    return [item for item in items if not item["group"] or item["id"] in chosen]


def copy_files(cfg: dict, folder: str | Path, tokens: dict, items: list[dict]) -> tuple[list[str], list[str]]:
    created, skipped = [], []
    for item in items:
        try:
            path, made = ensure_file(cfg, item, folder, tokens)
        except (OSError, ValueError) as exc:
            skipped.append("%s: %s" % (item["label"], exc))
            continue
        if made:
            created.append(str(path))
    return created, skipped


def read_choices(cfg: dict, frontmatter: dict | None) -> dict[str, str]:
    """{group: item id | NONE} from a note's frontmatter (unset groups are left out)."""
    data = frontmatter if isinstance(frontmatter, dict) else {}
    picked = {}
    for group_id, group in specs(cfg)[1].items():
        value = resolve_option(group, data.get(group_id))
        if value is not None:
            picked[group_id] = value
    return picked


def frontmatter_values(cfg: dict, choices: dict[str, str]) -> dict[str, str]:
    values = {}
    for group_id, value in choices.items():
        item = item_by_id(cfg, value)
        values[group_id] = NONE_LABEL if value == NONE else (item["label"] if item else value)
    return values


def pick_message(cfg: dict) -> str:
    groups = specs(cfg)[1]
    return "Choose %s on the project page (Project files)" % " and ".join(
        group["label"].lower() for group in groups.values()
    )


def with_link(names: list[str], folder: str | Path, link: str) -> list[str]:
    if not link or not str(folder or "") or not notes.lp(Path(folder) / link).is_file():
        return names
    return [link] + [name for name in names if name.lower() != link.lower()]


def status(cfg: dict, folder: str | Path, tokens: dict, frontmatter: dict | None, numbers=()) -> list[dict]:
    """Rows for the project page: always-copied files, then one row per group."""
    items, groups = specs(cfg)
    choices = read_choices(cfg, frontmatter)
    rows = []

    def file_row(item: dict, matches: list[str], link: str) -> dict:
        row = {"item": item["id"], "matches": matches, "linked": link if matches[:1] == [link] else ""}
        if matches:
            row.update(file=matches[0], exists=True, error="")
        else:
            try:
                name = dest_name(item, tokens)
            except ValueError as exc:
                return dict(row, file="", exists=False, error=str(exc))
            row.update(file=name, exists=False, error="")
        if item.get("per_part"):
            parts = []
            for part in custom_parts(frontmatter):
                try:
                    part_name = part_dest_name(item, tokens, part)
                except ValueError:
                    continue
                found = find_existing(Path(folder), part_name) if str(folder or "") else None
                parts.append(
                    {
                        "part_number": part["part_number"],
                        "name": part["name"],
                        "file": found.name if found else part_name,
                        "exists": found is not None,
                    }
                )
            if parts:
                row["parts"] = parts
        return row

    names = folder_names(folder)
    for item in items:
        if not item["group"]:
            link = linked_name(frontmatter, item["id"])
            matches = with_link(find_matches(cfg, item, folder, tokens, numbers, frontmatter, names), folder, link)
            rows.append(dict(file_row(item, matches, link), label=item["label"], group=None))
    for group_id, group in groups.items():
        value = choices.get(group_id, "")
        found = group_matches(cfg, group, folder, tokens, numbers, frontmatter, value)
        if not value and found:
            value = infer_choice(found)
        link = linked_name(frontmatter, group_id)
        matches = with_link([name for _item, name in found], folder, link)
        row = {"label": group["label"], "group": group, "choice": value, "item": "", "file": "", "exists": False, "error": "", "matches": matches}
        item = item_by_id(cfg, value) if value and value != NONE else None
        if item:
            row.update(file_row(item, matches, link))
        elif matches:
            row.update(item=group_id, file=matches[0], exists=True, linked=link if matches[:1] == [link] else "")
        rows.append(row)
    return rows


def groups_for_ui(cfg: dict) -> list[dict]:
    return [
        {
            "id": group["id"],
            "label": group["label"],
            "none_allowed": group["none_allowed"],
            "default": group["default"],
            "repeat": group["repeat"] or (REPEAT_FORMS if group["id"] == "project_document" else ""),
            "options": [{"id": item["id"], "label": item["label"], "levels": item["levels"]} for item in group["options"]],
        }
        for group in specs(cfg)[1].values()
    ]


REPEAT_FORMS = "repeat_forms"


def default_choice(group: dict, level: str) -> str:
    """Option preselected for a project level: the group's repeat pick on L#R, else the option listing the
    level, else the group default."""
    base, repeat = rules.parse_level(level)
    if repeat and group.get("repeat"):
        return group["repeat"]
    for option in group.get("options") or []:
        if base and base in (option.get("levels") or []):
            return option["id"]
    return group.get("default") or ""
