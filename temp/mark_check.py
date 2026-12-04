import json
import sys

import yaml

sys.path.insert(0, ".")
from tracker import rules as rules_mod
from tracker import tracker as tracker_mod
from tracker.models import Project
from tracker.sources import ape_sheet

INITIALS = sys.argv[1] if len(sys.argv) > 1 else "MC"
snap = json.load(open("temp/snapshot.json", encoding="utf-8"))
cfg = yaml.safe_load(open("tracker/config.yaml", encoding="utf-8"))
rows = ape_sheet.load(cfg, download=False)["rows"]
rules = rules_mod.load_rules("tracker/rules.yaml")

projects = []
for data in snap["projects"]:
    if data.get("archived"):
        continue
    project = Project(name=data["name"], folder=data.get("folder") or "")
    project.so = list(data.get("so") or [])
    project.qte = list(data.get("qte") or [])
    project.project_no = data.get("project_no") or ""
    project.customer = data.get("customer") or ""
    project.so_dismissed = list(data.get("so_dismissed") or [])
    projects.append(project)

from tracker import matcher

VAULT = r"\\reno-ns15\Company_Drive\APE_AE\Mark_Cunningham\PROJECTS"
for project in matcher.build_projects(VAULT, ["General"], matcher.LAYOUT_CUSTOMER):
    if " - " in project.customer:
        project.so_dismissed = []
        projects.append(project)

pending = {entry["message_id"]: dict(entry) for entry in snap["pending"]}
before = sum(1 for e in pending.values() if (e.get("status") or "new") == "new")
pending = {k: e for k, e in pending.items() if not tracker_mod.stale_assignment(k, e, rules, {})}
emails = [e for e in pending.values() if not e.get("source") and e.get("status") == "new"]

pending = ape_sheet.migrate_row_ids(pending)
pending = tracker_mod.rebuild_pending(
    pending, "sheet", lambda kept: ape_sheet.sheet_pending(rows, INITIALS, projects, kept, "2026-12-04T00:00:00")
)
sheet = [e for e in pending.values() if e.get("source") == "sheet" and e.get("status") == "new"]

ids = ape_sheet.project_ids(rows)
completed = ape_sheet.completed_keys(rows)
owned = ape_sheet.owned_jobs(projects, ids)
waiting = ape_sheet.waiting_jobs({k: e for k, e in pending.items() if e.get("status") == "new" and e.get("source") != "schedule"}, ids)
dismissed = {so for p in projects for so in p.so_dismissed}
schedule = []
for e in pending.values():
    if e.get("source") != "schedule" or e.get("status") != "new":
        continue
    parsed = e.get("parsed") or {}
    keys = {"so": set(parsed.get("so") or ()), "qte": set(parsed.get("qte") or ()), "project_no": {parsed.get("project_no")} - {""}}
    if (keys["so"] & completed["so"]) or (keys["qte"] & completed["qte"]):
        continue
    if ape_sheet.same_job_elsewhere(keys, ids, owned, waiting, dismissed):
        continue
    waiting |= ape_sheet.job_ids(keys, ids)
    schedule.append(e)

print("before: %d waiting" % before)
print("after: %d (email %d, sheet %d, schedule %d)" % (len(emails) + len(sheet) + len(schedule), len(emails), len(sheet), len(schedule)))
for label, items in (("email", emails), ("sheet", sheet), ("schedule", schedule)):
    for e in items:
        print("  %-8s %s" % (label, str(e.get("subject"))[:110]))
