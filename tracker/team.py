"""Team status sharing on R: (manager view).

Layout under team.shared_dir (default R:/APE_AE/Project):
- team.js                    roster, appended by each hub on its first publish; roles are edited by hand
- <Name>/status.json|.js     one writer: that person's hub
- _requests/<id>.json        reassign request, written by any hub on the roster
- _requests/<id>.<who>.json  replies: the new owner ("imported", "merged", "declined"), the previous owner
                             ("acknowledged", "cleaned") or anyone allowed to cancel ("cancelled")
- Team Status.html           read-only page for PMs (opened from R:, loads the .js files with script tags)
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import time
import uuid
from datetime import date, datetime
from pathlib import Path

from . import backup, matcher

HERE = Path(__file__).resolve().parent
PAGE_SOURCE = HERE / "team_page" / "Team Status.html"
VIEW_SOURCE = HERE / "team_page" / "team_view.js"
ROSTER_NAME = "team.js"
REQUESTS_DIR = "_requests"
DEFAULT_SHARED = "R:/APE_AE/Project"
ROSTER_PREFIX = "window.TEAM_ROSTER = "
PMS_PREFIX = "window.TEAM_PMS = "
# Known PM initials (MS Project "PM" column). team.js TEAM_PMS adds to / overrides these.
KNOWN_PMS = {
    "AA": "Aman Aman",
    "CD": "Chris Derby",
    "CH": "Cindy Heinrich",
    "DM": "Diane Martin",
    "MS": "Matt Sturdivant",
    "ST": "Scott Thompson",
}
STATUS_PREFIX = "window.TEAM_STATUS = window.TEAM_STATUS || {};\nwindow.TEAM_STATUS[%s] = "
SCHEMA = 1


def conf(cfg: dict) -> dict:
    raw = (cfg or {}).get("team") or {}
    return raw if isinstance(raw, dict) else {}


def shared_dir(cfg: dict) -> Path:
    return Path(str(conf(cfg).get("shared_dir") or DEFAULT_SHARED))


def me(cfg: dict) -> dict:
    raw = (cfg or {}).get("me") or {}
    return {"name": str(raw.get("name") or "").strip(), "email": str(raw.get("email") or "").strip()}


def person_dir_name(name: str) -> str:
    return matcher.sanitize_name(name or "") or "Unknown"


def same_person(entry: dict, who: dict) -> bool:
    email = str(who.get("email") or "").lower()
    if email and str(entry.get("email") or "").lower() == email:
        return True
    name = re.sub(r"\s+", " ", str(who.get("name") or "")).strip().lower()
    return bool(name) and re.sub(r"\s+", " ", str(entry.get("name") or "")).strip().lower() == name


def available(cfg: dict) -> tuple[bool, str]:
    """Team files only move while R: is up: never from the backup vault."""
    if (cfg.get("offline") or {}).get("active"):
        return False, "working offline; waits until R: is back"
    root = shared_dir(cfg)
    if not backup.reachable(root):
        return False, "%s is not reachable; waits until R: is back" % root
    return True, ""


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp_", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ---------------------------------------------------------------- roster

def read_team_file(cfg: dict) -> dict:
    """{"TEAM_ROSTER": [...], "TEAM_PMS": {...}} from team.js (one `window.NAME = <json>;` per variable)."""
    try:
        text = (shared_dir(cfg) / ROSTER_NAME).read_text(encoding="utf-8")
    except OSError:
        return {}
    out = {}
    parts = re.split(r"^window\.(TEAM_[A-Z]+)\s*=\s*", text, flags=re.M)
    for name, body in zip(parts[1::2], parts[2::2]):
        try:
            out[name] = json.loads(body.strip().rstrip(";"))
        except ValueError:
            pass
    return out


def read_roster(cfg: dict) -> list[dict]:
    data = read_team_file(cfg).get("TEAM_ROSTER")
    return [row for row in data or [] if isinstance(row, dict) and row.get("name")]


def file_pms(data: dict) -> dict:
    pms = data.get("TEAM_PMS")
    return {str(k).strip().upper(): str(v).strip() for k, v in pms.items() if k and v} if isinstance(pms, dict) else {}


def read_pms(cfg: dict) -> dict:
    return {**KNOWN_PMS, **file_pms(read_team_file(cfg))}


def ensure_pms(cfg: dict) -> None:
    """Write the known PM names into team.js when it lacks any of them (keeps hand edits)."""
    data = read_team_file(cfg)
    have = file_pms(data)
    if "TEAM_ROSTER" not in data or all(key in have for key in KNOWN_PMS):
        return
    _write_atomic(shared_dir(cfg) / ROSTER_NAME, roster_text(read_roster(cfg), {**KNOWN_PMS, **have}))


def roster_text(rows: list[dict], pms: dict | None = None) -> str:
    text = ROSTER_PREFIX + json.dumps(rows, indent=2) + ";\n"
    if pms:
        text += PMS_PREFIX + json.dumps(pms, indent=2, sort_keys=True) + ";\n"
    return text


def pm_name(value: str, pms: dict) -> str:
    initials = pm_initials(value)
    return pms.get(initials.upper(), initials)


def ensure_member(cfg: dict, attempts: int = 3) -> dict:
    """Append me to team.js when missing (first publish). Rewrites, re-reads and retries if another hub raced us."""
    who = me(cfg)
    if not who["name"]:
        return {}
    for _attempt in range(attempts):
        rows = read_roster(cfg)
        found = next((row for row in rows if same_person(row, who)), None)
        if found is not None:
            return found
        entry = {"name": who["name"], "email": who["email"], "folder": person_dir_name(who["name"]), "role": ""}
        _write_atomic(shared_dir(cfg) / ROSTER_NAME, roster_text(rows + [entry], read_pms(cfg)))
        time.sleep(0.2)
        if any(same_person(row, who) for row in read_roster(cfg)):
            return entry
    return {}


def can_reassign(cfg: dict, roster: list[dict] | None = None) -> bool:
    who = me(cfg)
    rows = read_roster(cfg) if roster is None else roster
    return on_roster(rows, who)


def on_roster(rows: list[dict], person: dict) -> bool:
    """Anyone on the team roster may reassign and cancel; requests are signed with who asked."""
    return bool(person.get("name")) and any(same_person(row, person) for row in rows)


def manager_mode(cfg: dict, roster: list[dict] | None = None) -> bool:
    return bool(conf(cfg).get("manager_mode")) or can_reassign(cfg, roster)


# ---------------------------------------------------------------- status

def _iso(value) -> date | None:
    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def pm_initials(value: str) -> str:
    return re.sub(r"\s*\(.*\)\s*$", "", str(value or "")).strip()


def project_status(row: dict, today: date, pms: dict | None = None) -> dict:
    tasks = [task for task in row.get("tasks") or [] if task.get("id")]
    open_tasks = [task for task in tasks if (task.get("mark") or " ") == " "]
    overdue = [task for task in open_tasks if _iso(task.get("due")) and _iso(task.get("due")) < today]
    upcoming = sorted((task for task in open_tasks if _iso(task.get("due"))), key=lambda task: task["due"])
    sched = row.get("schedule") or {}
    starts = [task.get("start") for task in tasks if task.get("start")]
    dues = [task.get("due") for task in tasks if task.get("due")]
    sheet = row.get("sheet") or {}
    return {
        "key": row.get("key") or "",
        "name": row.get("name") or "",
        "customer": row.get("customer") or "",
        "so": list(row.get("so") or []),
        "qte": list(row.get("qte") or []),
        "project_no": row.get("project_no") or "",
        "level": row.get("level") or sched.get("level") or "",
        "stage": row.get("stage") or "",
        "pm": pm_name(str(sched.get("pm") or sheet.get("pm_name") or ""), pms or {}),
        "start": sched.get("start") or (min(starts) if starts else ""),
        "finish": sched.get("finish") or (max(dues) if dues else ""),
        "dates_from": "schedule" if sched.get("start") or sched.get("finish") else ("tasks" if starts or dues else ""),
        "schedule_project": row.get("schedule_project") or "",
        "phases": [
            {
                "name": str(phase.get("name") or ""),
                "start": str(phase.get("start") or ""),
                "finish": str(phase.get("finish") or ""),
                "pct": phase.get("pct") or 0,
                "people": list(phase.get("people") or []),
            }
            for phase in sched.get("phases") or []
        ],
        "tasks_total": len(tasks),
        "tasks_done": len([task for task in tasks if (task.get("mark") or " ") != " "]),
        "overdue": [{"title": task.get("title") or "", "due": task.get("due")} for task in overdue],
        "next_due": ({"title": upcoming[0].get("title") or "", "due": upcoming[0]["due"]} if upcoming else None),
        "ship_date": row.get("ship_date") or "",
        "flags": list(row.get("owner_flags") or []),
        "reassigned_to": row.get("reassigned_to") or "",
        "reassign_id": row.get("reassign_id") or "",
        "folder": row.get("folder") or "",
    }


def build_status(cfg: dict, snapshot: dict, archived: dict, today: date) -> dict:
    who = me(cfg)
    pms = read_pms(cfg)
    rows = [
        project_status(row, today, pms)
        for row in snapshot.get("projects") or []
        if row.get("key") not in archived
    ]
    return {
        "schema": SCHEMA,
        "name": who["name"],
        "email": who["email"],
        "generated": snapshot.get("generated") or datetime.now().astimezone().isoformat(timespec="seconds"),
        "today": today.isoformat(),
        "projects": rows,
    }


def publish(cfg: dict, snapshot: dict, archived: dict, today: date) -> dict:
    """Write my status.json/.js, join the roster on first publish, and drop the PM page in place."""
    if not conf(cfg).get("publish"):
        return {"ok": False, "skipped": "team.publish is off"}
    who = me(cfg)
    if not who["name"]:
        return {"ok": False, "skipped": "me.name is not set"}
    ok, why = available(cfg)
    if not ok:
        return {"ok": False, "skipped": why}
    root = shared_dir(cfg)
    member = ensure_member(cfg)
    try:
        ensure_pms(cfg)
    except OSError:
        pass
    outgoing = {}
    for request in my_transfers(cfg)["outgoing"]:
        if request.get("state") in ("pending", "imported"):
            outgoing[str(request.get("key") or "")] = request
            if request.get("from_folder"):
                outgoing["folder:" + str(request["from_folder"]).lower()] = request
    for row in snapshot.get("projects") or []:
        # by folder too: requests made before projects were keyed by Sales Order carry the old key
        request = outgoing.get("folder:" + str(row.get("folder") or "").lower()) or outgoing.get(str(row.get("key") or ""))
        if request:
            row["reassigned_to"] = request.get("to") or ""
            row["reassign_id"] = request.get("id") if request.get("state") == "pending" else ""
    status = build_status(cfg, snapshot, archived, today)
    folder = root / str(member.get("folder") or person_dir_name(who["name"]))
    _write_atomic(folder / "status.json", json.dumps(status, indent=2) + "\n")
    _write_atomic(folder / "status.js", STATUS_PREFIX % json.dumps(who["name"]) + json.dumps(status) + ";\n")
    for source in (PAGE_SOURCE, VIEW_SOURCE):
        target = root / source.name
        try:
            if source.is_file() and (not target.is_file() or target.read_bytes() != source.read_bytes()):
                shutil.copyfile(source, target)
        except OSError:
            pass
    return {"ok": True, "folder": str(folder), "projects": len(status["projects"]), "joined": bool(member)}


def load_statuses(cfg: dict, roster: list[dict] | None = None) -> list[dict]:
    rows = read_roster(cfg) if roster is None else roster
    out = []
    for member in rows:
        path = shared_dir(cfg) / str(member.get("folder") or person_dir_name(member.get("name") or "")) / "status.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {"name": member.get("name"), "projects": [], "missing": True}
        data["role"] = member.get("role") or ""
        data.setdefault("name", member.get("name"))
        out.append(data)
    return out


# ---------------------------------------------------------------- reassignment

def _requests(cfg: dict) -> Path:
    return shared_dir(cfg) / REQUESTS_DIR


def write_request(cfg: dict, project: dict, from_name: str, to_name: str, roster: list[dict] | None = None) -> dict:
    rows = read_roster(cfg) if roster is None else roster
    if not can_reassign(cfg, rows):
        raise PermissionError("only people on the team roster can reassign")
    ok, why = available(cfg)
    if not ok:
        raise OSError(why)
    if not any(same_person(row, {"name": to_name}) for row in rows):
        raise ValueError("%s is not on the team roster" % to_name)
    if same_person({"name": from_name}, {"name": to_name}):
        raise ValueError("the project already belongs to %s" % to_name)
    if _local_only(cfg, str(project.get("folder") or "")):
        raise ValueError("%s's folder is on their own computer (%s); move it to the shared drive first" % (from_name, project.get("folder")))
    request = {
        "id": datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6],
        "key": str(project.get("key") or ""),
        "name": str(project.get("name") or ""),
        "customer": str(project.get("customer") or ""),
        "so": list(project.get("so") or []),
        "qte": list(project.get("qte") or []),
        "project_no": str(project.get("project_no") or ""),
        "from": from_name,
        "from_folder": str(project.get("folder") or ""),
        "to": to_name,
        "by": me(cfg)["name"],
        "created": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    _write_atomic(_requests(cfg) / (request["id"] + ".json"), json.dumps(request, indent=2) + "\n")
    return request


def _is_network(text: str) -> bool:
    return backup.network_path(text).replace("/", "\\").startswith("\\\\")


def _local_only(cfg: dict, folder: str) -> bool:
    """True when the team folder is on the network but this project folder is on someone's own disk."""
    return bool(folder) and _is_network(str(shared_dir(cfg))) and not _is_network(folder)


DONE_STATES = ("imported", "merged")


def _reply_name(request_id: str, who: str) -> str:
    return "%s.%s.json" % (request_id, re.sub(r"[^a-z0-9]+", "_", who.lower()).strip("_"))


def list_requests(cfg: dict, roster: list[dict] | None = None) -> list[dict]:
    """Valid requests (writer on the roster) with their replies attached."""
    rows = read_roster(cfg) if roster is None else roster
    folder = _requests(cfg)
    try:
        names = sorted(entry.name for entry in folder.iterdir() if entry.suffix == ".json")
    except OSError:
        return []
    reply_files: dict[str, list[str]] = {}
    for name in names:
        if name.count(".") == 2:
            reply_files.setdefault(name.split(".")[0], []).append(name)
    out = []
    for name in names:
        if name.count(".") != 1:
            continue
        try:
            request = json.loads((folder / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        by = {"name": request.get("by") or ""}
        if not on_roster(rows, by):
            continue
        replies = {}
        for who in (request.get("from") or "", request.get("to") or ""):
            try:
                replies[who] = json.loads((folder / _reply_name(request["id"], who)).read_text(encoding="utf-8"))
            except (OSError, ValueError, KeyError):
                pass
        request["replies"] = replies
        new_status = (replies.get(request.get("to") or "") or {}).get("status")
        request["cancelled"] = None
        for reply_name in reply_files.get(str(request.get("id") or ""), []):
            try:
                reply = json.loads((folder / reply_name).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if reply.get("status") == "cancelled" and may_cancel(rows, request, {"name": reply.get("by") or ""}):
                request["cancelled"] = reply
        if new_status in DONE_STATES:
            request["state"] = "imported"
            request["merged"] = new_status == "merged"
        elif request["cancelled"]:
            request["state"] = "cancelled"
        elif new_status == "declined":
            request["state"] = "declined"
        else:
            request["state"] = "pending"
        out.append(request)
    return out


def may_cancel(rows: list[dict], request: dict, person: dict) -> bool:
    """Anyone on the team roster (the request records who asked)."""
    return on_roster(rows, person)


def cancel_transfer(cfg: dict, request: dict, roster: list[dict] | None = None) -> None:
    rows = read_roster(cfg) if roster is None else roster
    if request.get("state") != "pending":
        raise ValueError("this transfer is already %s" % request.get("state"))
    if not may_cancel(rows, request, me(cfg)):
        raise PermissionError("only people on the team roster can cancel a transfer")
    write_reply(cfg, request, "cancelled")


def write_reply(cfg: dict, request: dict, status: str, extra: dict | None = None) -> None:
    who = me(cfg)["name"]
    reply = dict(extra or {}, status=status, by=who, at=datetime.now().astimezone().isoformat(timespec="seconds"))
    _write_atomic(_requests(cfg) / _reply_name(request["id"], who), json.dumps(reply, indent=2) + "\n")


def my_transfers(cfg: dict, roster: list[dict] | None = None) -> dict:
    who = me(cfg)
    incoming, outgoing = [], []
    for request in list_requests(cfg, roster):
        request["replied"] = request.get("state") == "cancelled" or any(same_person({"name": name}, who) for name in request.get("replies") or {})
        if same_person({"name": request.get("to")}, who):
            incoming.append(request)
        elif same_person({"name": request.get("from")}, who):
            outgoing.append(request)
    return {"incoming": incoming, "outgoing": outgoing}


def import_target(cfg: dict, request: dict) -> Path:
    if str(request.get("key") or "").startswith("TRT-"):
        name = matcher.sanitize_name(str(request.get("name") or request.get("key")))
        return Path(str(cfg.get("vault") or "")) / matcher.TRT_DIR / name
    rel = matcher.folder_name_for(
        request.get("customer") or "",
        list(request.get("so") or []),
        list(request.get("qte") or []),
        request.get("project_no") or "",
        matcher.folder_layout(cfg),
    )
    return Path(str(cfg.get("vault") or "")) / Path(*rel.split("/"))


def import_transfer(cfg: dict, request: dict) -> dict:
    """Copy the previous owner's folder into my vault. Never overwrites: refuses when the target exists."""
    source = _transfer_source(cfg, request)
    target = import_target(cfg, request)
    if target.exists():
        raise FileExistsError("%s already exists in your vault; use Merge to add the files to it" % target)
    shutil.copytree(source, target)
    write_reply(cfg, request, "imported", {"folder": str(target)})
    return {"folder": str(target)}


def _transfer_source(cfg: dict, request: dict) -> Path:
    ok, why = available(cfg)
    if not ok:
        raise OSError(why)
    if not same_person({"name": request.get("to")}, me(cfg)):
        raise PermissionError("this transfer is for %s" % request.get("to"))
    if request.get("state") not in (None, "pending"):
        raise ValueError("this transfer is %s" % request.get("state"))
    text = str(request.get("from_folder") or "")
    source = Path(text)
    if not source.is_dir():
        if _local_only(cfg, text):
            raise FileNotFoundError("%s's folder is on their own computer (%s), not the shared drive; ask them to cancel and reassign from a shared folder" % (request.get("from"), text))
        raise FileNotFoundError("the previous owner's folder is not reachable: %s" % source)
    return source


PREVIOUS_NOTES_DIR = "Previous owner notes"


def _keep_both(path: Path) -> Path:
    """Windows 'keep both' naming: name (2).ext, name (3).ext, ..."""
    count = 2
    while True:
        candidate = path.with_name("%s (%d)%s" % (path.stem, count, path.suffix))
        if not candidate.exists():
            return candidate
        count += 1


def _same_bytes(a: Path, b: Path) -> bool:
    if a.stat().st_size != b.stat().st_size:
        return False
    with a.open("rb") as fa, b.open("rb") as fb:
        while True:
            chunk = fa.read(1 << 20)
            if chunk != fb.read(1 << 20):
                return False
            if not chunk:
                return True


def merge_candidates(cfg: dict, request: dict, projects: list[dict]) -> list[dict]:
    """My vault's project folders, the ones sharing a number with the transfer first."""
    vault = str(cfg.get("vault") or "")
    numbers = {str(n).upper() for n in list(request.get("so") or []) + list(request.get("qte") or []) + [request.get("project_no") or ""] if n}
    out = []
    for row in projects:
        folder = str(row.get("folder") or "")
        if not folder or not backup.relative_under(vault, folder) or not Path(folder).is_dir():
            continue
        mine = {str(n).upper() for n in list(row.get("so") or []) + list(row.get("qte") or []) + [row.get("project_no") or ""] if n}
        out.append({"folder": folder, "rel": backup.relative_under(vault, folder), "name": row.get("name") or Path(folder).name, "match": bool(numbers & mine)})
    out.sort(key=lambda item: (not item["match"], item["rel"].lower()))
    return out


def merge_transfer(cfg: dict, request: dict, target_text: str) -> dict:
    """Copy the previous owner's files into a folder I already have. Never overwrites: a clashing name gets
    ' (2)', identical files are skipped, and their top-level notes go to 'Previous owner notes'."""
    source = _transfer_source(cfg, request)
    vault = str(cfg.get("vault") or "")
    target = Path(target_text)
    if not target_text or not backup.relative_under(vault, target) or not target.is_dir():
        raise ValueError("pick a project folder inside your vault")
    if backup.relative_under(source, target) or os.path.normcase(os.path.normpath(backup.network_path(str(source)))) == os.path.normcase(os.path.normpath(backup.network_path(str(target)))):
        raise ValueError("that is the previous owner's own folder")
    files: dict[str, str] = {}
    renamed, skipped = [], []
    for path in sorted(p for p in source.rglob("*") if p.is_file()):
        rel = path.relative_to(source).as_posix()
        dest_rel = (PREVIOUS_NOTES_DIR + "/" + rel) if _is_note(rel.lower()) else rel
        dest = target / Path(*dest_rel.split("/"))
        if dest.exists():
            if dest.is_file() and _same_bytes(path, dest):
                files[rel] = dest_rel
                skipped.append(rel)
                continue
            dest = _keep_both(dest)
            renamed.append(rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest)
        files[rel] = dest.relative_to(target).as_posix()
    write_reply(cfg, request, "merged", {"folder": str(target), "files": files, "renamed": len(renamed), "skipped": len(skipped)})
    return {"folder": str(target), "copied": len(files) - len(skipped), "renamed": len(renamed), "skipped": len(skipped)}


def _sizes(root: Path) -> dict[str, int]:
    return {path.relative_to(root).as_posix().lower(): path.stat().st_size for path in root.rglob("*") if path.is_file()}


def _is_note(rel: str) -> bool:
    """The project note at the top of the folder: the new owner's hub rewrites it, so its size never matches."""
    return "/" not in rel and rel.endswith(".md")


def _free_path(target: Path) -> Path:
    candidate, count = target, 2
    while candidate.exists():
        candidate = target.with_name("%s (%d)" % (target.name, count))
        count += 1
    return candidate


def _note_in(folder: Path, old: Path | None) -> str:
    names = sorted(path.name for path in old.glob("*.md")) if old and old.is_dir() else []
    for name in names:
        if (folder / name).is_file():
            return str(folder / name)
    found = sorted(folder.glob("*.md"))
    return str(found[0]) if found else ""


def finish_outgoing(cfg: dict, reassigned: dict, roster: list[dict] | None = None) -> list[str]:
    """After the new owner imported a project of mine: check their copy has every file of mine with the same size,
    move my folder into <vault>/_Reassigned and remember who has it now (reassigned is state reassigned_projects,
    updated in place). Only moves folders inside my own vault; never overwrites."""
    ok, _why = available(cfg)
    if not ok:
        return []
    vault = Path(str(cfg.get("vault") or ""))
    done = {str(entry.get("id")) for entry in reassigned.values() if isinstance(entry, dict)}
    lines = []
    for request in my_transfers(cfg, roster)["outgoing"]:
        if request.get("state") != "imported" or str(request.get("id")) in done:
            continue
        if ((request.get("replies") or {}).get(request.get("from") or "") or {}).get("status") == "cleaned":
            continue
        name = request.get("name") or request.get("key") or ""
        to = request.get("to") or ""
        reply = (request.get("replies") or {}).get(to) or {}
        new = Path(str(reply.get("folder") or ""))
        if not reply.get("folder") or not new.is_dir():
            lines.append("%s: %s's copy is not reachable (%s); keeping my folder" % (name, to, reply.get("folder") or "no folder"))
            continue
        source = Path(str(request.get("from_folder") or ""))
        old_copy = ""
        note = _note_in(new, source)
        if source.is_dir():
            rel = backup.relative_under(vault, source)
            if not rel:
                lines.append("%s: %s is not in my vault; left alone" % (name, source))
                continue
            if not note:
                lines.append("%s: %s's copy has no project note; keeping my folder" % (name, to))
                continue
            mine, theirs = _sizes(source), _sizes(new)
            if request.get("merged"):
                where = {str(k).lower(): str(v).lower() for k, v in (reply.get("files") or {}).items()}
                differ = sorted(path for path, size in mine.items() if theirs.get(where.get(path, "\0")) != size)
            else:
                differ = sorted(path for path, size in mine.items() if theirs.get(path) != size and not _is_note(path))
            if differ:
                lines.append("%s: %s's copy lacks or differs in %d file(s) (%s); keeping my folder" % (name, to, len(differ), differ[0]))
                continue
            target = _free_path(vault / matcher.REASSIGNED_DIR / Path(*rel.split("/")))
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(source), str(target))
            parent = source.parent
            try:
                if backup.relative_under(vault, parent) and not any(parent.iterdir()):
                    parent.rmdir()
            except OSError:
                pass
            old_copy = str(target)
        numbers = sorted(set(request.get("so") or []) | set(request.get("qte") or []) | ({request["project_no"]} if request.get("project_no") else set()))
        reassigned[str(request.get("key") or request.get("id"))] = {
            "id": request.get("id"),
            "name": name,
            "customer": request.get("customer") or "",
            "to": to,
            "folder": str(new),
            "note": note,
            "old_copy": old_copy,
            "numbers": numbers,
            "at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        write_reply(cfg, request, "cleaned", {"old_copy": old_copy})
        lines.append("%s: now %s's; my folder moved to %s" % (name, to, old_copy or "(it was already gone)"))
    return lines


def reassigned_numbers(reassigned: dict) -> set[str]:
    return {str(number) for entry in (reassigned or {}).values() if isinstance(entry, dict) for number in entry.get("numbers") or []}


# ---------------------------------------------------------------- mismatch flags

def owner_flags(cfg: dict, row: dict, schedule_people: list[dict] | None, schedule_mine: bool | None) -> list[str]:
    """Why this project may not be mine any more: the schedule or the APE sheet names someone else."""
    flags = []
    who = me(cfg)
    if schedule_mine is False:
        names = ", ".join(p.get("name") or "" for p in schedule_people or [] if p.get("name"))
        flags.append("Schedule does not list you%s" % (" (lists %s)" % names if names else ""))
    sheet_ae = str(((row.get("sheet") or {}).get("ae_name")) or "").strip()
    if sheet_ae and " " in sheet_ae and not same_person({"name": sheet_ae}, who):
        flags.append("APE sheet AE is %s" % sheet_ae)
    return flags
