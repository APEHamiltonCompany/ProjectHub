from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tracker import compliance
from tracker.hub.app import create_app
from tests.test_hub import HOST, ORIGIN

RULES = ROOT / "tracker" / "rules.yaml"
DAY = 86400


def write(path: Path, text: str, age_days: float = 0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    stamp = time.time() - age_days * DAY
    os.utime(path, (stamp, stamp))
    return path


class NameTests(unittest.TestCase):
    def test_which_files_are_sheets(self):
        self.assertTrue(compliance.is_sheet_name("APE Custom 0207753 Compliance_V1.0.1.docx"))
        self.assertTrue(compliance.is_sheet_name("Genetech SO-271068 Part Compliance Testing.docx"))
        for name in ("~$E Custom 0207782 Compliance_V1.0.0.docx", "APE Custom 020XXXX Compliance_V1.0.3.docx",
                     "APE Custom 020_placeholder_Compliance_V1.0.3.docx", "APE Custom 0207753 Compliance.dotx",
                     "TimeEstimates SO-1.xlsx"):
            self.assertFalse(compliance.is_sheet_name(name), name)

    def test_routing(self):
        self.assertEqual(compliance.kind_of("APE Part 0207548-002 Compliance_V1.0.0.docx"), "custom")
        self.assertEqual(compliance.kind_of("APE Custom 0207514-001 0207514-002 Compliance_V1.0.3.docx"), "custom")
        self.assertEqual(compliance.kind_of("APE Custom 0205807 RMA SO-166484 Compliance_V1.0.3.docx"), "custom")
        self.assertEqual(compliance.kind_of("APE Custom 6610032-01 Compliance_V1.0.0.docx"), "standard")
        self.assertEqual(compliance.kind_of("APE Part 10106807 easyCode Compliance_V1.0.0.docx"), "standard")
        self.assertEqual(compliance.kind_of("APE CustomSO-271732 Compliance_V1.0.3.docx"), "")
        self.assertEqual(compliance.kind_of("Abbvie QTE-053243 Part Compliance Testing 1.0.1.docx"), "")

    def test_family_and_version(self):
        names = ("APE Part 0207548-002 Compliance_V1.0.0.docx", "APE Part 0207548-002 Compliance_V1.0.3.docx",
                 "APE Part 0207548-002 Compliance_V1.0.0 (2026-04-14).docx", "APE Part 0207548-002 Compliance_V1.0.0 (2).docx",
                 "APE Part 0207548-002 Compliance.docx")
        self.assertEqual(len({compliance.family(name) for name in names}), 1)
        self.assertEqual(compliance.version(names[1]), (1, 0, 3))
        self.assertEqual(compliance.version(names[4]), (0,))
        self.assertEqual(compliance.version("Abbvie QTE-053243 Part Compliance Testing 1.0.1.docx"), (1, 0, 1))

    def test_default_target_is_server_path(self):
        dirs = compliance.targets({})
        self.assertTrue(str(dirs["custom"]).replace("/", "\\").startswith("\\\\reno-ns15\\Company_Drive\\"))
        self.assertEqual(dirs["standard"].name, "Standard Parts")


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.forms = self.root / "forms"
        (self.forms / "Custom Parts").mkdir(parents=True)
        (self.forms / "Standard Parts").mkdir(parents=True)
        self.project = self.root / "vault" / "Acme" / "SO-1"
        self.cfg = {"compliance_forms": {"root": str(self.forms)}}

    def tearDown(self):
        self.tmp.cleanup()

    def custom(self, *parts) -> Path:
        return self.forms.joinpath("Custom Parts", *parts)

    def run_project(self):
        return compliance.run(self.cfg, [("SO-1", self.project)])

    def test_new_sheets_and_multiple_sheets(self):
        write(self.project / "APE Custom 0207001-001 Compliance_V1.0.0.docx", "a")
        write(self.project / "Docs" / "APE Custom 0207001-002 Compliance_V1.0.0.docx", "b")
        write(self.project / "APE Custom 6610032-01 Compliance_V1.0.0.docx", "c")
        write(self.project / "APE Custom 020XXXX Compliance_V1.0.3.docx", "template")
        write(self.project / "~$E Custom 0207001-001 Compliance_V1.0.0.docx", "lock")
        write(self.project / "Arima QTE-053282 Compliance_V1.0.3.docx", "d")
        summary = self.run_project()
        self.assertEqual(summary["copied"], 3)
        self.assertEqual(summary["no_number"], ["Arima QTE-053282 Compliance_V1.0.3.docx"])
        self.assertTrue(self.custom("APE Custom 0207001-001 Compliance_V1.0.0.docx").is_file())
        self.assertTrue(self.custom("APE Custom 0207001-002 Compliance_V1.0.0.docx").is_file())
        self.assertTrue((self.forms / "Standard Parts" / "APE Custom 6610032-01 Compliance_V1.0.0.docx").is_file())
        self.assertFalse(self.custom("APE Custom 020XXXX Compliance_V1.0.3.docx").exists())
        again = self.run_project()
        self.assertEqual((again["copied"], again["present"]), (0, 3))

    def test_newer_version_becomes_default_old_moves_to_history(self):
        write(self.custom("APE Part 0207548-002 Compliance_V1.0.0.docx"), "old", age_days=30)
        write(self.project / "APE Part 0207548-002 Compliance_V1.0.3.docx", "new", age_days=1)
        summary = self.run_project()
        self.assertEqual(summary["replaced"], 1)
        self.assertEqual(self.custom("APE Part 0207548-002 Compliance_V1.0.3.docx").read_text(encoding="utf-8"), "new")
        self.assertFalse(self.custom("APE Part 0207548-002 Compliance_V1.0.0.docx").exists())
        moved = list(self.custom("Previous Versions").iterdir())
        self.assertEqual(len(moved), 1)
        self.assertRegex(moved[0].name, r"^APE Part 0207548-002 Compliance_V1\.0\.0 \(\d{4}-\d{2}-\d{2}\)\.docx$")
        self.assertEqual(moved[0].read_text(encoding="utf-8"), "old")

    def test_same_version_newer_date_replaces_and_keeps_both(self):
        write(self.custom("APE Part 0207548-002 Compliance.docx"), "library", age_days=30)
        write(self.project / "APE Part 0207548-002 Compliance.docx", "project", age_days=1)
        self.run_project()
        self.assertEqual(self.custom("APE Part 0207548-002 Compliance.docx").read_text(encoding="utf-8"), "project")
        self.assertEqual([p.read_text(encoding="utf-8") for p in self.custom("Previous Versions").iterdir()], ["library"])

    def test_older_project_copy_goes_to_history(self):
        write(self.custom("APE Part 0207548-002 Compliance_V1.0.3.docx"), "library", age_days=1)
        write(self.project / "APE Part 0207548-002 Compliance_V1.0.0.docx", "project", age_days=30)
        summary = self.run_project()
        self.assertEqual(summary["history"], 1)
        self.assertEqual(self.custom("APE Part 0207548-002 Compliance_V1.0.3.docx").read_text(encoding="utf-8"), "library")
        names = [p.name for p in self.custom("Previous Versions").iterdir()]
        self.assertEqual(len(names), 1)
        self.assertTrue(names[0].startswith("APE Part 0207548-002 Compliance_V1.0.0 ("))
        self.assertEqual(self.run_project()["present"], 1)

    def test_versions_in_one_project_settle_on_newest(self):
        write(self.project / "APE Custom 0207611 Compliance_V2.0.0.docx", "v2", age_days=1)
        write(self.project / "APE Custom 0207611 Compliance_V1.0.0.docx", "v1", age_days=5)
        summary = self.run_project()
        self.assertEqual((summary["copied"], summary["replaced"]), (1, 1))
        self.assertEqual([p.name for p in self.custom().iterdir() if p.is_file()], ["APE Custom 0207611 Compliance_V2.0.0.docx"])
        self.assertEqual(len(list(self.custom("Previous Versions").iterdir())), 1)

    def test_unreachable_library(self):
        write(self.project / "APE Custom 0207001 Compliance_V1.0.0.docx", "a")
        cfg = {"compliance_forms": {"root": str(self.root / "missing")}}
        summary = compliance.run(cfg, [("SO-1", self.project)])
        self.assertTrue(summary["unreachable"])
        self.assertEqual(len(summary["failed"]), 1)


class HubTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.vault = self.root / "vault"
        self.forms = self.root / "forms"
        (self.forms / "Custom Parts").mkdir(parents=True)
        (self.forms / "Standard Parts").mkdir(parents=True)
        self.folder = self.vault / "Acme" / "SO-1"
        self.old = self.vault / "Beta" / "SO-2"
        (self.folder / "SO-1.md").parent.mkdir(parents=True)
        (self.folder / "SO-1.md").write_text("---\nso: [SO-1]\n---\n", encoding="utf-8")
        write(self.folder / "APE Custom 0207001 Compliance_V1.0.0.docx", "a")
        write(self.old / "APE Custom 0207002-001 Compliance_V1.0.0.docx", "b")
        self.snapshot_path = self.root / "snapshot.json"
        self.state_path = self.root / "state.json"
        cfg = {
            "vault": str(self.vault), "project_folder_layout": "customer/so",
            "state_path": str(self.state_path), "snapshot_path": str(self.snapshot_path),
            "log_path": str(self.root / "last_run.log"), "backup_root": str(self.root / "backups"),
            "templates_dir": str(self.root / "templates_out"), "rules_path": str(RULES),
            "me": {"name": "Test User"}, "hub": {"port": 8765, "refresh_minutes": 15, "toast": False},
            "tools": {"wire_diagram_builder": ""}, "compliance_forms": {"root": str(self.forms)},
        }
        config_path = self.root / "config.yaml"
        config_path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
        self.state_path.write_text(json.dumps({"archived_projects": {"SO-2": {"rel": "Beta/SO-2", "at": "2026-11-01T08:00:00"}}}), encoding="utf-8")
        self.snapshot_path.write_text(json.dumps({
            "generated": "2026-12-03T06:30:00-08:00", "today": "2026-12-03", "pending": [], "unmatched": [],
            "projects": [self.project("SO-1", self.folder, "Acme"), self.project("SO-2", self.old, "Beta")],
        }), encoding="utf-8")
        self.app = create_app(config_path, port=8765, no_refresh=True, runner=lambda: 0)
        self.app.testing = True

    def tearDown(self):
        self.tmp.cleanup()

    def project(self, key, folder, customer):
        return {
            "key": key, "name": folder.name, "folder": str(folder), "note_path": str(folder / (folder.name + ".md")),
            "customer": customer, "project_no": "", "so": [key], "qte": [], "stage": "Completion", "tasks": [], "emails": [],
            "team": [], "links": [],
        }

    def post(self, url: str, payload: dict):
        headers = dict(HOST, Origin=ORIGIN)
        headers["X-Hub-Token"] = self.app.config["HUB_TOKEN"]
        return self.app.test_client().post(url, json=payload, headers=headers)

    def wait(self) -> dict:
        for _ in range(200):
            data = self.app.test_client().get("/api/compliance/status", headers=HOST).get_json()
            if not data["running"]:
                return data
            time.sleep(0.05)
        self.fail("compliance job did not finish")

    def test_archive_copies_and_records(self):
        response = self.post("/api/projects/archive", {"key": "SO-1"})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        data = response.get_json()
        self.assertEqual(data["compliance"]["copied"], 1)
        self.assertIn("1 compliance page copied", data["compliance_message"])
        self.assertTrue((self.forms / "Custom Parts" / "APE Custom 0207001 Compliance_V1.0.0.docx").is_file())
        stored = json.loads(self.state_path.read_text(encoding="utf-8"))["archived_projects"]["SO-1"]
        self.assertEqual(stored["compliance"]["copied"], 1)
        html = self.app.test_client().get("/projects", headers=HOST).get_data(as_text=True)
        self.assertIn("1 copied", html)
        self.assertIn('data-action="compliance-scan"', html)

    def test_backfill_preview_then_copy(self):
        self.assertEqual(self.post("/api/compliance/scan", {}).status_code, 200)
        data = self.wait()
        self.assertEqual([row["name"] for row in data["rows"]], ["APE Custom 0207002-001 Compliance_V1.0.0.docx"])
        self.assertFalse((self.forms / "Custom Parts" / "APE Custom 0207002-001 Compliance_V1.0.0.docx").exists())
        self.assertEqual(self.post("/api/compliance/copy", {"ids": [data["rows"][0]["id"]]}).status_code, 200)
        done = self.wait()
        self.assertEqual(done["result"]["copied"], 1)
        self.assertTrue((self.forms / "Custom Parts" / "APE Custom 0207002-001 Compliance_V1.0.0.docx").is_file())
        self.post("/api/compliance/scan", {})
        self.assertEqual(self.wait()["rows"], [])

    def test_copy_rejects_unknown_ids(self):
        self.assertEqual(self.post("/api/compliance/copy", {"ids": ["C:/elsewhere/x.docx"]}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
