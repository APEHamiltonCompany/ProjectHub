from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tracker import matcher, notes, team
from tracker import tracker as tracker_mod
from tracker import trt
from tracker.hub.app import create_app
from tracker.models import Email
from tracker.sources import ape_sheet
from tests.test_hub import HOST, ORIGIN

RULES = ROOT / "tracker" / "rules.yaml"
CPR = "https://hamiltonmarketing.sharepoint.com/:w:/s/RNOAPE/IQA92CgnO4fRSJrt_1ACK3RIAWmBVXn1cT3dEX26G0REFNo"
TEER_BODY = (
    "Hi TRT,\r\n\r\nPlease review the CPR linked below.\r\n\r\nCustomer would like to automate the TEER device.\r\n\r\n"
    "A pre-sale Design Review is Required: Yes\r\nPricing Needed: Yes, pending\r\n"
    "TRT Response Needed by: 12-04-2026\r\nLink to CPR in Project Page:  Link <%s>\r\n" % CPR
)


def mail(subject: str, body: str = TEER_BODY, when: datetime | None = None, mid: str = "") -> Email:
    return Email(
        message_id=mid or "m-" + subject, subject=subject, sender="Dan Hamman <dan@example.com>", to="", cc="",
        date=when or datetime(2026, 11, 23, 15, tzinfo=timezone.utc), body_text=body, entry_id="E1",
    )


def presales(tab="Active", row=179, sk="0207868", url=CPR + "?CID=abc", ae="CU", assigned="2026-11-20", customer="Vertex"):
    keys = matcher.extract_keys("Pre-Sales " + sk)
    return {
        "tab": tab, "row": row, "customer": customer, "so": "Pre-Sales", "sk": sk, "description": "TEER automation",
        "ae": ae, "assigned": assigned, "so_status": "", "comments": "Waiting on vendor", "need_by": "",
        "project_page": url, "keys": {name: sorted(values) for name, values in keys.items()},
    }


class ParseTests(unittest.TestCase):
    def test_originals_only(self):
        self.assertTrue(trt.is_trt_original("TRT | TEER Device Integration | 2026 11 13"))
        self.assertTrue(trt.is_trt_original("  trt| x"))
        for subject in ("FW: TRT | TEER", "RE: TRT | TEER", "Fwd: TRT | x", "TRTs are due", "Project Assignment - TRT | x"):
            self.assertFalse(trt.is_trt_original(subject), subject)

    def test_subject_dates(self):
        self.assertEqual(trt.parse_subject("TRT | TEER Device Integration | 2026 11 13")["date"], "2026-11-13")
        self.assertEqual(trt.parse_subject("TRT | HCS 10X Genomics Singapore | 2026-10-19")["date"], "2026-10-19")
        self.assertEqual(trt.parse_subject("TRT | Something | 04MAY2026")["date"], "2026-05-04")
        self.assertEqual(trt.parse_subject("TRT | Something | 04MAY2026")["description"], "Something")
        self.assertEqual(trt.parse_subject("TRT | Only description")["date"], "")

    def test_body(self):
        parsed = trt.parse_body(TEER_BODY)
        self.assertEqual(parsed["response_by"], "2026-12-04")
        self.assertEqual(parsed["cpr"], CPR)
        self.assertEqual(parsed["request"], "Customer would like to automate the TEER device.")
        self.assertEqual(trt.parse_body("TRT Response Needed by: 10-21-26")["response_by"], "2026-10-21")

    def test_norm_url_drops_query(self):
        self.assertEqual(trt.norm_url(CPR + "?CID=1&x=2"), trt.norm_url(CPR))


class CollectTests(unittest.TestCase):
    def test_new_entry_and_forwards_ignored(self):
        entries = trt.collect([mail("TRT | TEER Device Integration | 2026 11 13"), mail("FW: TRT | Other | 2026 11 13")], {})
        self.assertEqual(list(entries), ["TRT-teer-device-integration"])
        entry = entries["TRT-teer-device-integration"]
        self.assertEqual((entry["requester"], entry["response_by"], entry["status"]), ("Dan Hamman", "2026-12-04", "new"))
        self.assertEqual(entry["open"], {"kind": "outlook", "entry_id": "E1"})

    def test_dismissed_stays_dismissed(self):
        entries = trt.collect([mail("TRT | TEER Device Integration | 2026 11 13")], {})
        entries["TRT-teer-device-integration"]["status"] = "dismissed"
        again = trt.collect([mail("TRT | TEER Device Integration | 2026 11 13", mid="m2")], entries)
        self.assertEqual(again["TRT-teer-device-integration"]["status"], "dismissed")
        renamed = trt.collect([mail("TRT | TEER renamed | 2026 11 14", mid="m3")], entries)
        self.assertNotIn("TRT-teer-renamed", renamed)

    def test_sheet_link_by_cpr_url(self):
        entries = trt.collect([mail("TRT | TEER Device Integration | 2026 11 13")], {})
        rows = [presales(tab="New", row=3133), presales()]
        trt.link_sheet(entries, rows, "CU")
        entry = entries["TRT-teer-device-integration"]
        self.assertEqual((entry["sk"], entry["customer"], entry["sheet"]["tab"]), ("0207868", "Vertex", "Active"))
        self.assertEqual(trt.sheet_only(rows, "CU", entries, date(2026, 12, 3)), {})

    def test_sheet_only_rows_and_dismissed_rows(self):
        rows = [presales(sk="0207999", url="https://x/other?CID=1", customer="Acme")]
        found = trt.sheet_only(rows, "CU", {}, date(2026, 12, 3))
        self.assertEqual(len(found), 1)
        entry = next(iter(found.values()))
        self.assertEqual((entry["source"], entry["sk"], entry["customer"]), ("sheet", "0207999", "Acme"))
        entry["status"] = "dismissed"
        self.assertEqual(trt.sheet_only(rows, "CU", found, date(2026, 12, 3)), {})
        self.assertEqual(trt.sheet_only(rows, "XY", {}, date(2026, 12, 3)), {})

    def test_email_takes_over_sheet_entry(self):
        sheet = trt.sheet_only([presales()], "CU", {}, date(2026, 12, 3))
        entries = trt.collect([mail("TRT | TEER Device Integration | 2026 11 13")], sheet)
        self.assertEqual(len(entries), 1)
        entry = next(iter(entries.values()))
        self.assertEqual((entry["source"], entry["requester"]), ("email", "Dan Hamman"))


class SheetPendingTests(unittest.TestCase):
    def test_presales_rows_are_not_pending(self):
        rows = [presales(), dict(presales(sk="0207111"), so="SO-300001", keys={"so": ["SO-300001"], "qte": [], "project_no": ["0207111"]})]
        out = ape_sheet.sheet_pending(rows, "CU", [], {}, "2026-12-03T08:00:00-08:00")
        self.assertEqual(sorted(out), ["sheet-SO-300001"])


class VaultTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self.tmp.name) / "vault"
        (self.vault / "Acme SO-300001 0207111").mkdir(parents=True)
        self.cfg = {"vault": str(self.vault)}

    def tearDown(self):
        self.tmp.cleanup()

    def test_track_creates_folder_note_and_tasks(self):
        entry = trt.collect([mail("TRT | TEER Device Integration | 2026 11 13")], {})["TRT-teer-device-integration"]
        entry["sk"] = "0207868"
        result = trt.track(self.cfg, entry, date(2026, 12, 3), save_msg=False)
        folder = self.vault / "TRT" / "TEER Device Integration"
        self.assertEqual(Path(result["folder"]), folder)
        data, _raw, body = notes.split_frontmatter(Path(result["note_path"]).read_text(encoding="utf-8"))
        self.assertTrue(data["trt"])
        self.assertEqual((data["sk"], data["response_by"], data["requester"]), ("0207868", "2026-12-04", "Dan Hamman"))
        self.assertIn("Review CPR", body)
        self.assertIn("Send TRT response", body)
        self.assertIn("2026-12-04", body)
        self.assertEqual((entry["status"], entry["key"], entry["folder"]), ("tracked", "TRT-teer-device-integration", "TRT/TEER Device Integration"))

    def test_scan_keeps_trt_folders_separate(self):
        entry = trt.collect([mail("TRT | TEER Device Integration | 2026 11 13")], {})["TRT-teer-device-integration"]
        trt.track(self.cfg, entry, date(2026, 12, 3), save_msg=False)
        projects, _frozen, _clashes = tracker_mod.scan_projects(self.cfg, {}, {})
        keys = sorted(project.key for project in projects)
        self.assertEqual(keys, ["SO-300001", "TRT-teer-device-integration"])
        found = next(project for project in projects if trt.is_key(project.key))
        self.assertEqual((found.stage, found.project_no, found.so), ("TRTs", "", []))
        self.assertEqual([folder.name for folder, _c in matcher.project_dirs(self.vault)], ["Acme SO-300001 0207111"])

    def test_fill_notes_adds_sk(self):
        entry = trt.collect([mail("TRT | TEER Device Integration | 2026 11 13")], {})["TRT-teer-device-integration"]
        result = trt.track(self.cfg, entry, date(2026, 12, 3), save_msg=False)
        entry["sk"] = "0207868"
        self.assertEqual(trt.fill_notes(self.cfg, {entry["id"]: entry}), [result["note_path"]])
        data = notes.split_frontmatter(Path(result["note_path"]).read_text(encoding="utf-8"))[0]
        self.assertEqual(data["sk"], "0207868")

    def test_import_target_for_trt(self):
        target = team.import_target(self.cfg, {"key": "TRT-teer", "name": "TEER Device Integration"})
        self.assertEqual(target, self.vault / "TRT" / "TEER Device Integration")


class HubTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.vault = self.root / "vault"
        self.vault.mkdir()
        self.snapshot_path = self.root / "snapshot.json"
        self.state_path = self.root / "state.json"
        cfg = {
            "vault": str(self.vault), "state_path": str(self.state_path), "snapshot_path": str(self.snapshot_path),
            "log_path": str(self.root / "last_run.log"), "backup_root": str(self.root / "backups"),
            "templates_dir": str(self.root / "templates_out"), "rules_path": str(RULES),
            "me": {"name": "Test User"}, "hub": {"port": 8765, "refresh_minutes": 15, "toast": False},
            "tools": {"wire_diagram_builder": ""},
        }
        config_path = self.root / "config.yaml"
        config_path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
        entries = trt.collect([mail("TRT | TEER Device Integration | 2026 11 13")], {})
        self.state_path.write_text(json.dumps({"trt_requests": entries}), encoding="utf-8")
        self.snapshot_path.write_text(json.dumps({
            "generated": "2026-12-03T06:30:00-08:00", "today": "2026-12-03", "pending": [], "unmatched": [], "projects": [],
            "trt_sheet_rows": [trt.sheet_summary(presales())],
        }), encoding="utf-8")
        self.runs = []
        self.app = create_app(config_path, port=8765, no_refresh=True, runner=lambda: self.runs.append(1) or 0)
        self.app.testing = True
        self.app.config["TRT_SAVE_MSG"] = False

    def tearDown(self):
        self.tmp.cleanup()

    def post(self, url: str, payload: dict):
        headers = dict(HOST, Origin=ORIGIN)
        headers["X-Hub-Token"] = self.app.config["HUB_TOKEN"]
        return self.app.test_client().post(url, json=payload, headers=headers)

    def stored(self) -> dict:
        return json.loads(self.state_path.read_text(encoding="utf-8"))["trt_requests"]["TRT-teer-device-integration"]

    def test_dashboard_lists_trt(self):
        html = self.app.test_client().get("/", headers=HOST).get_data(as_text=True)
        self.assertIn("TRT requests", html)
        self.assertIn("TEER Device Integration", html)
        self.assertIn('data-action="trt-track"', html)
        self.assertIn('data-action="trt-link"', html)

    def test_dismiss_and_undo(self):
        self.assertEqual(self.post("/api/trt/dismiss", {"id": "TRT-teer-device-integration"}).status_code, 200)
        self.assertEqual(self.stored()["status"], "dismissed")
        html = self.app.test_client().get("/projects", headers=HOST).get_data(as_text=True)
        self.assertIn("Dismissed TRTs", html)
        self.assertIn('data-action="trt-undismiss"', html)
        self.assertEqual(self.post("/api/trt/undismiss", {"id": "TRT-teer-device-integration"}).status_code, 200)
        self.assertEqual(self.stored()["status"], "new")

    def test_track_creates_folder(self):
        response = self.post("/api/trt/track", {"id": "TRT-teer-device-integration"})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertTrue((self.vault / "TRT" / "TEER Device Integration" / "TEER Device Integration.md").is_file())
        self.assertEqual(self.stored()["status"], "tracked")

    def test_link_sheet_row(self):
        response = self.post("/api/trt/link", {"id": "TRT-teer-device-integration", "tab": "Active", "row": "179"})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertEqual((self.stored()["sk"], self.stored()["link"]), ("0207868", {"tab": "Active", "row": "179"}))
        self.assertEqual(self.post("/api/trt/link", {"id": "TRT-teer-device-integration", "tab": "New", "row": "1"}).status_code, 404)

    def test_board_column_first(self):
        snap = json.loads(self.snapshot_path.read_text(encoding="utf-8"))
        folder = self.vault / "TRT" / "TEER"
        snap["projects"] = [{
            "key": "TRT-teer", "name": "TEER", "folder": str(folder), "note_path": None, "customer": "Vertex",
            "stage": "TRTs", "trt": True, "sk": "0207868", "sheet": {"so_status": "Quoting", "comments": "Waiting on vendor"},
            "so": [], "qte": [], "project_no": "", "tasks": [], "emails": [], "team": [], "links": [],
        }]
        self.snapshot_path.write_text(json.dumps(snap), encoding="utf-8")
        html = self.app.test_client().get("/", headers=HOST).get_data(as_text=True)
        self.assertIn("<h2>TRTs</h2>", html)
        self.assertIn("sheet: Quoting", html)
        self.assertIn("Waiting on vendor", html)
        self.assertLess(html.index("<h2>TRTs</h2>"), html.index("<h2>Pre-Kickoff</h2>"))


if __name__ == "__main__":
    unittest.main()
