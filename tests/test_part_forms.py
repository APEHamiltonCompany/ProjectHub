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

from tracker import compliance, notes
from tracker import projects as projects_mod
from tracker.hub.app import create_app
from tests.test_file_templates import NOTE_TEXT, FileTemplateTests
from tests.test_hub import HOST, ORIGIN

FORMS = [
    "APE Part 0207566-001 Compliance_V1.0.0.docx",
    "APE Part 0207566-001 Compliance_V1.0.1.docx",
    "APE Part 0207566-001 Compliance_V1.0.0 (2).docx",
    "APE Part 0207566 Compliance_V1.0.0.docx",
    "APE Part 0207566-002 Compliance.docx",
    "APE Custom 0207548-006 & -007 Compliance_V1.0.0.docx",
    "APE Part 0207536-001_002_003 Compliance.docx",
    "APE Part 0207076 Compliance_V1.0.0 - Copy.docx",
    "APE Part 0207999 Notes.docx",
]


SUBJECT = "Project Assignment - Acme | SO-1 | 0207566-001 | Plate | L1R"


def make_library(root: Path) -> Path:
    custom = root / "Custom Parts"
    (custom / "Previous Versions").mkdir(parents=True)
    for index, name in enumerate(FORMS):
        (custom / name).write_bytes(name.encode("utf-8"))
        stamp = time.time() - 1000 + index
        os.utime(custom / name, (stamp, stamp))
    (custom / "Previous Versions" / "APE Part 0207566-001 Compliance_V0.9.0.docx").write_bytes(b"old")
    return custom


class FormNameTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.custom = make_library(self.root)
        self.cfg = {"compliance_forms": {"root": str(self.root)}}

    def tearDown(self):
        self.tmp.cleanup()

    def test_form_parts_reads_every_naming_style(self):
        cases = {
            "APE Custom 0207514-001 0207514-002 Compliance_V1.0.3.docx": {"0207514": {"001", "002"}},
            "APE Part 0207536-001_002_003 Compliance.docx": {"0207536": {"001", "002", "003"}},
            "APE Custom 0207548-006 & -007 Compliance_V1.0.0.docx": {"0207548": {"006", "007"}},
            "APE Custom 0207559-001_-002 Compliance.docx": {"0207559": {"001", "002"}},
            "APE Part 0207353_001 Compliance_V1.0.0.docx": {"0207353": {"001"}},
            "APE Custom 0207394-002-03 Compliance_V1.0.3.docx": {"0207394": {"002"}},
            "APE Part 0207353 Compliance_V1.0.0.docx": {"0207353": set()},
        }
        for name, expected in cases.items():
            self.assertEqual(compliance.form_parts(name), expected, name)

    def test_split_part(self):
        self.assertEqual(compliance.split_part("0207852-001"), ("0207852", "001"))
        self.assertEqual(compliance.split_part("0207777"), ("0207777", ""))
        self.assertEqual(compliance.split_part("SK-999"), ("", ""))

    def test_find_ranks_newest_first_then_older_options(self):
        forms = compliance.find_part_forms(self.cfg, "0207566-001")
        self.assertEqual(
            [(form["file"], form["rank"], form["older"]) for form in forms],
            [
                ("APE Part 0207566-001 Compliance_V1.0.1.docx", 0, False),
                ("APE Part 0207566 Compliance_V1.0.0.docx", 1, False),
                ("APE Part 0207566-002 Compliance.docx", 2, False),
                ("APE Part 0207566-001 Compliance_V1.0.0.docx", 0, True),
                ("Previous Versions/APE Part 0207566-001 Compliance_V0.9.0.docx", 0, True),
            ],
        )
        self.assertEqual(forms[0]["version"], "1.0.1")
        self.assertEqual(forms[2]["label"], "Other dash number")
        self.assertIn("older version", forms[3]["label"])
        self.assertIn("Previous Versions", forms[4]["label"])
        shared = compliance.find_part_forms(self.cfg, "0207548-007")
        self.assertEqual([form["name"] for form in shared], ["APE Custom 0207548-006 & -007 Compliance_V1.0.0.docx"])
        self.assertEqual(compliance.find_part_forms(self.cfg, "0207076"), [])
        self.assertEqual(compliance.find_part_forms(self.cfg, "0207999"), [])

    def test_repeat_parts_from_subject(self):
        self.assertEqual(compliance.subject_parts("Project Assignment - Exact | SO-1 | 0206618, 0207840 | STAR | L1R"), ["0206618", "0207840"])
        self.assertEqual(compliance.subject_parts(SUBJECT), ["0207566-001"])
        self.assertEqual(compliance.subject_parts("GSK SO-1 Kickoff Notification 0207523"), [])
        self.assertEqual(compliance.repeat_parts([SUBJECT, SUBJECT], ["0207566-001", "0207000", "SK-1", ""]), ["0207566-001", "0207000"])

    def test_assignment_picks_newest_form_per_part(self):
        self.assertEqual(
            projects_mod.repeat_forms(self.cfg, {"subject": "Project Assignment - A | SO-1 | 0207566-001, 0207548-007 | x | L1R"}),
            (["APE Part 0207566-001 Compliance_V1.0.1.docx", "APE Custom 0207548-006 & -007 Compliance_V1.0.0.docx"], ""),
        )
        forms, notice = projects_mod.repeat_forms(self.cfg, {"subject": "Project Assignment - A | SO-1 | 0207566-001, 0207076 | x | L1R"})
        self.assertEqual((forms, notice), (["APE Part 0207566-001 Compliance_V1.0.1.docx"], "repeat part forms: none saved for 0207076"))
        self.assertEqual(projects_mod.repeat_forms(self.cfg, {"subject": "Project Assignment - A | SO-1 | 0207076 | x | L1R"})[0], [])
        gone = {"compliance_forms": {"root": str(self.root / "gone")}}
        self.assertIn("Compliance template copied", projects_mod.repeat_forms(gone, {"subject": SUBJECT})[1])

    def test_unreachable_library(self):
        with self.assertRaises(FileNotFoundError):
            compliance.find_part_forms({"compliance_forms": {"root": str(self.root / "gone")}}, "0207566")

    def test_copy_keeps_name_and_never_overwrites(self):
        project = self.root / "project"
        project.mkdir()
        name = "APE Part 0207566-001 Compliance_V1.0.1.docx"
        target, made = compliance.copy_part_form(self.cfg, name, project)
        self.assertTrue(made)
        self.assertEqual(target, project / name)
        target.write_bytes(b"edited")
        again, made = compliance.copy_part_form(self.cfg, name, project)
        self.assertFalse(made)
        self.assertEqual(again.read_bytes(), b"edited")
        self.assertEqual(compliance.forms_in_folder("0207566-001", [name, "notes.txt"]), [name])
        old, made = compliance.copy_part_form(self.cfg, "Previous Versions/APE Part 0207566-001 Compliance_V0.9.0.docx", project)
        self.assertTrue(made)
        self.assertEqual((old.name, old.read_bytes()), ("APE Part 0207566-001 Compliance_V0.9.0.docx", b"old"))

    def test_copy_rejects_paths_outside_the_library(self):
        project = self.root / "project"
        project.mkdir()
        outside = self.root / "APE Part 0207566 Compliance_V9.0.0.docx"
        outside.write_bytes(b"x")
        bad_names = (
            "../" + outside.name, str(outside), "Previous Versions/../../" + outside.name,
            "Other/APE Part 0207566-001 Compliance_V1.0.1.docx", "Previous Versions/notes.txt", "notes.txt",
        )
        for bad in bad_names:
            with self.assertRaises((ValueError, FileNotFoundError)):
                compliance.copy_part_form(self.cfg, bad, project)
        self.assertEqual(list(project.iterdir()), [])


class PartFormsHubTests(unittest.TestCase):
    build_app_base = FileTemplateTests.build_app
    project = FileTemplateTests.project
    snapshot = FileTemplateTests.snapshot
    templates = FileTemplateTests.templates

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.vault = self.root / "vault"
        self.folder = self.vault / "Acme SO-1 0207000"
        self.folder.mkdir(parents=True)
        self.note = self.folder / "Acme SO-1 0207000.md"
        self.note.write_text(
            NOTE_TEXT.replace("---\n", '---\ncustom_parts: [{part_number: "0207566-001", name: "Plate"}]\n', 1),
            encoding="utf-8",
        )
        self.source = self.root / "unused.xlsx"
        self.source.write_bytes(b"x")
        self.state_path = self.root / "state.json"
        self.snapshot_path = self.root / "snapshot.json"
        self.config_path = self.root / "config.yaml"
        self.custom = make_library(self.root / "forms")
        self.launched = []

    def tearDown(self):
        self.tmp.cleanup()

    def build(self, level: str, subject: str = SUBJECT):
        self.build_app_base(project=dict(self.project(), level=level, emails=[{"subject": subject}]))
        cfg = yaml.safe_load(self.config_path.read_text(encoding="utf-8"))
        cfg["compliance_forms"] = {"root": str(self.root / "forms")}
        self.config_path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
        app = create_app(self.config_path, port=8765, no_refresh=True, runner=lambda: 0)
        app.testing = True
        app.config["LAUNCHER"] = self.launched.append
        self.app = app
        return app

    def post(self, url: str, payload: dict):
        headers = dict(HOST, Origin=ORIGIN)
        headers["X-Hub-Token"] = self.app.config["HUB_TOKEN"]
        return self.app.test_client().post(url, json=payload, headers=headers)

    def test_repeat_project_finds_and_copies(self):
        client = self.build("L1R").test_client()
        html = client.get("/p/0207000", headers=HOST).get_data(as_text=True)
        self.assertIn("Repeat parts", html)
        self.assertNotIn("Custom parts", html)
        self.assertIn('data-part="0207566-001"', html)
        self.assertIn("not in project", html)
        found = client.get("/api/projects/part_forms?key=0207000&part=0207566-001", headers=HOST)
        self.assertEqual(found.status_code, 200)
        names = [form["name"] for form in found.get_json()["forms"]]
        self.assertEqual(names[0], "APE Part 0207566-001 Compliance_V1.0.1.docx")
        response = self.post("/api/projects/part_forms/copy", {"key": "0207000", "files": [names[0]]})
        self.assertEqual(response.status_code, 200)
        target = self.folder / names[0]
        self.assertEqual(response.get_json()["created"], [str(target)])
        self.assertEqual(self.launched, [str(target)])
        again = client.get("/api/projects/part_forms?key=0207000&part=0207566-001", headers=HOST).get_json()
        self.assertTrue(again["forms"][0]["in_project"])
        self.assertIn("in project", client.get("/p/0207000", headers=HOST).get_data(as_text=True))

    def test_part_typed_in_the_find_box_is_kept(self):
        client = self.build("L1R", "Kickoff Notification").test_client()
        html = client.get("/p/0207000", headers=HOST).get_data(as_text=True)
        self.assertIn("No 020 in the assignment subject", html)
        self.assertIn('data-input="repeat-part-input"', html)
        name = "APE Part 0207566-002 Compliance.docx"
        response = self.post("/api/projects/part_forms/copy", {"key": "0207000", "part": "0207566-002", "files": [name]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(notes.split_frontmatter(notes.read_text(self.note)[0])[0]["repeat_parts"], ["0207566-002"])
        html = client.get("/p/0207000", headers=HOST).get_data(as_text=True)
        self.assertIn('data-part="0207566-002"', html)
        self.post("/api/projects/part_forms/copy", {"key": "0207000", "part": "0207566-002", "files": [name]})
        self.assertEqual(notes.split_frontmatter(notes.read_text(self.note)[0])[0]["repeat_parts"], ["0207566-002"])

    def test_not_offered_on_first_time_projects(self):
        client = self.build("L1").test_client()
        html = client.get("/p/0207000", headers=HOST).get_data(as_text=True)
        self.assertNotIn('data-action="part-forms"', html)
        self.assertNotIn("Repeat parts", html)
        self.assertIn("Custom parts", html)
        found = client.get("/api/projects/part_forms?key=0207000&part=0207566-001", headers=HOST)
        self.assertEqual(found.status_code, 400)
        name = "APE Part 0207566-001 Compliance_V1.0.1.docx"
        self.assertEqual(self.post("/api/projects/part_forms/copy", {"key": "0207000", "files": [name]}).status_code, 400)
        self.assertFalse((self.folder / name).exists())

    def test_copy_outside_library_rejected(self):
        self.build("L2R")
        response = self.post("/api/projects/part_forms/copy", {"key": "0207000", "files": ["../../x.docx"]})
        self.assertEqual(response.status_code, 400)

    def test_new_assignment_cards_grouped_with_level_defaults_and_form_picker(self):
        from tests.test_project_files import example_project_files

        self.build("L1R")
        cfg = yaml.safe_load(self.config_path.read_text(encoding="utf-8"))
        cfg["project_files"] = example_project_files()
        self.config_path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
        app = create_app(self.config_path, port=8765, no_refresh=True, runner=lambda: 0)
        app.testing = True
        pending = {
            "m1": {"message_id": "m1", "subject": SUBJECT, "status": "new", "parsed": {"customer": "Acme", "so": ["SO-1"], "level": "L1R"}},
            "sheet-SO-2": {"message_id": "sheet-SO-2", "subject": "Tracker sheet - Beta | SO-2", "status": "new", "source": "sheet", "parsed": {"customer": "Beta", "so": ["SO-2"], "level": "L2"}},
        }
        self.state_path.write_text(json.dumps({"ui": {}, "pending": pending}), encoding="utf-8")
        client = app.test_client()
        html = client.get("/", headers=HOST).get_data(as_text=True)
        self.assertIn('data-fold="pending-email"', html)
        self.assertIn('data-fold="pending-sheet"', html)
        self.assertNotIn('data-fold="pending-schedule"', html)
        self.assertNotIn("FROM TRACKER SHEET", html)
        email, sheet = html.split('data-fold="pending-sheet"')
        self.assertIn('<option value="none" selected>None</option>', email)
        self.assertIn('<option value="repeat_forms" selected>Repeat part forms</option>', email)
        self.assertIn('<option value="test_matrix_l2l3" selected>L2L3</option>', sheet)
        self.assertIn('<option value="compliance" selected>Compliance</option>', sheet)
        self.assertNotIn("repeat_forms", sheet)
        found = client.get("/api/pending/part_forms?message_id=m1", headers=HOST).get_json()
        self.assertEqual([part["part"] for part in found["parts"]], ["0207566-001"])
        picks = [form["name"] for form in found["parts"][0]["forms"] if form["pick"]]
        self.assertEqual(picks, ["APE Part 0207566-001 Compliance_V1.0.1.docx"])
        self.assertEqual(client.get("/api/pending/part_forms?message_id=nope", headers=HOST).status_code, 404)


if __name__ == "__main__":
    unittest.main()
