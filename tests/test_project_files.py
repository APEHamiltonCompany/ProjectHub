from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tracker import docx_fill, extract, matcher, notes, project_files as pf
from tracker import projects as projects_mod
from tracker.hub.app import create_app
from tracker.models import Email
from tests.test_file_templates import NOTE_TEXT, FileTemplateTests
from tests.test_hub import HOST, ORIGIN

EXAMPLE = ROOT / "tracker" / "config.example.yaml"
REAL_COMPLIANCE = Path("R:/APE_AE/TEMPLATES/Generic Test Checklists/APE Custom 020XXXX Compliance_V1.0.3.docx")
DOCX_NS = (
    'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
    'xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml"'
)
PART_PARAGRAPH = (
    '<w:p><w:pPr><w:spacing w:after="0"/></w:pPr>'
    '<w:r><w:rPr><w:b/><w:bCs/><w:sz w:val="20"/></w:rPr><w:t>Part Number</w:t></w:r>'
    '<w:r><w:rPr><w:b/><w:sz w:val="20"/></w:rPr><w:t xml:space="preserve">: </w:t></w:r>'
    '<w:r><w:rPr><w:u w:val="single"/></w:rPr><w:tab/><w:t xml:space="preserve">      </w:t></w:r>'
    '<w:r><w:rPr><w:sz w:val="20"/></w:rPr><w:t>Barcode</w:t></w:r>'
    '<w:r><w:rPr><w:sz w:val="20"/></w:rPr><w:t xml:space="preserve">: </w:t></w:r>'
    '</w:p>'
)
DESCRIPTION_PARAGRAPH = (
    '<w:p><w:pPr><w:spacing w:after="0"/></w:pPr>'
    '<w:r><w:rPr><w:b/><w:bCs/><w:sz w:val="20"/></w:rPr><w:t xml:space="preserve">Description: </w:t></w:r>'
    '<w:r><w:rPr><w:u w:val="single"/></w:rPr><w:tab/></w:r>'
    '</w:p>'
)
TAG_PARAGRAPH = (
    '<w:p><w:sdt><w:sdtPr><w:rPr><w:sz w:val="20"/></w:rPr><w:id w:val="1"/>'
    '<w:tag w:val="part_number"/><w:showingPlcHdr/>'
    '<w14:checkbox><w14:checked w14:val="0"/></w14:checkbox></w:sdtPr><w:sdtEndPr/>'
    '<w:sdtContent><w:r><w:rPr><w:sz w:val="20"/></w:rPr><w:t>Click here</w:t></w:r></w:sdtContent>'
    '</w:sdt></w:p>'
)


def make_docx(path: Path, body: str, extra: dict | None = None) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", b"<Types/>")
        archive.writestr(
            "word/document.xml",
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                "<w:document %s><w:body>%s</w:body></w:document>" % (DOCX_NS, body)
            ).encode("utf-8"),
        )
        for name, data in (extra or {}).items():
            archive.writestr(name, data)
    return path


def document_xml(path: Path) -> str:
    with zipfile.ZipFile(path) as archive:
        return archive.read("word/document.xml").decode("utf-8")



def make_templates(root: Path) -> Path:
    """A fake R:/APE_AE/TEMPLATES tree with the shapes found on the real share."""
    files = {
        "Time Estimate/TimeEstimates.xlsx": b"te",
        "Parts Request/PartsRequestSO-XXXXXXX.xlsx": b"pr",
        "Design Review Test Matrix/DesignReview_TestMatrix_L1Carrier.pptx": b"l1",
        "Design Review Test Matrix/DesignReview_TestMatrix_L2L3.pptx": b"l2l3",
        "Generic Test Checklists/APE Custom 020XXXX Compliance_V1.0.3.docx": b"comp",
        "Generic Test Checklists/~$E Custom 020XXXX Compliance_V1.0.3.docx": b"lock",
        "Apps Plan/Applications Development Plan Template v3.5.docx": b"v35",
        "Apps Plan/Applications Development Plan Template v3.6.docx": b"v36",
        "Apps Plan/Applications Development Plan Template v3.6 (1).docx": b"dup",
    }
    for rel, data in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    # the duplicate is the newest file; it must still lose to the real v3.6
    later = time.time() + 60
    os.utime(root / "Apps Plan/Applications Development Plan Template v3.6 (1).docx", (later, later))
    return root


def example_project_files() -> dict:
    return yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))["project_files"]


TOKENS = pf.tokens_for("Acme", ["SO-297037"], [], "0201234")


class ProjectFilesCoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = {"templates_root": str(make_templates(self.root / "tpl")), "project_files": example_project_files()}
        self.folder = self.root / "proj"
        self.folder.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_default_choice_by_level(self):
        groups = {group["id"]: group for group in pf.groups_for_ui(self.cfg)}
        matrix, document = groups["test_matrix"], groups["project_document"]
        self.assertEqual(pf.default_choice(matrix, "L1"), "test_matrix_l1")
        self.assertEqual(pf.default_choice(matrix, "L4"), "test_matrix_l2l3")
        self.assertEqual(pf.default_choice(matrix, "L2R"), "none")
        self.assertEqual(pf.default_choice(matrix, ""), "")
        self.assertEqual(pf.default_choice(document, "L3"), "compliance")
        self.assertEqual(pf.default_choice(document, ""), "compliance")
        self.assertEqual(pf.default_choice(document, "L1R"), "repeat_forms")

    def item(self, item_id):
        return pf.item_by_id(self.cfg, item_id)

    def test_names(self):
        names = {item["id"]: pf.dest_name(item, TOKENS) for item in pf.specs(self.cfg)[0]}
        self.assertEqual(
            names,
            {
                "time_estimate": "TimeEstimates SO-297037.xlsx",
                "parts_request": "PartsRequestSO-297037.xlsx",
                "test_matrix_l1": "DesignReview_TestMatrix_L1Carrier SO-297037.pptx",
                "test_matrix_l2l3": "DesignReview_TestMatrix_L2L3 SO-297037.pptx",
                "compliance": "APE Custom 0201234 Compliance_V1.0.0.docx",
                "apps_plan": "Applications Development Plan SO-297037.docx",
            },
        )

    def test_compliance_needs_project_number_only(self):
        self.assertEqual(
            pf.dest_name(self.item("compliance"), pf.tokens_for("Acme", [], [], "0201234")),
            "APE Custom 0201234 Compliance_V1.0.0.docx",
        )
        with self.assertRaisesRegex(ValueError, "project number"):
            pf.dest_name(self.item("compliance"), pf.tokens_for("Acme", ["SO-1"], [], ""))

    def test_ident_falls_back_to_qte_then_project_no(self):
        item = self.item("time_estimate")
        self.assertEqual(pf.dest_name(item, pf.tokens_for("A", [], ["QTE-9"], "0201234")), "TimeEstimates QTE-9.xlsx")
        self.assertEqual(pf.dest_name(item, pf.tokens_for("A", [], [], "0201234")), "TimeEstimates 0201234.xlsx")

    def test_source_picks_highest_version_and_skips_lock_and_duplicates(self):
        self.assertEqual(pf.find_source(self.cfg, self.item("apps_plan")).name, "Applications Development Plan Template v3.6.docx")
        self.assertEqual(pf.find_source(self.cfg, self.item("compliance")).name, "APE Custom 020XXXX Compliance_V1.0.3.docx")

    def test_never_overwrites(self):
        path, created = pf.ensure_file(self.cfg, self.item("time_estimate"), self.folder, TOKENS)
        self.assertTrue(created)
        path.write_bytes(b"edited")
        again, created = pf.ensure_file(self.cfg, self.item("time_estimate"), self.folder, TOKENS)
        self.assertFalse(created)
        self.assertEqual(again.read_bytes(), b"edited")
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ["TimeEstimates SO-297037.xlsx"])

    def test_missing_source_is_skipped(self):
        (self.root / "tpl/Parts Request/PartsRequestSO-XXXXXXX.xlsx").unlink()
        created, skipped = pf.copy_files(self.cfg, self.folder, TOKENS, pf.selected_items(self.cfg, {}))
        self.assertEqual([Path(p).name for p in created], ["TimeEstimates SO-297037.xlsx"])
        self.assertEqual(len(skipped), 1)
        self.assertIn("Parts request", skipped[0])

    def test_validate_choices(self):
        picked, errors = pf.validate_choices(self.cfg, {"test_matrix": "None", "project_document": "Compliance"})
        self.assertEqual(errors, [])
        self.assertEqual(picked, {"test_matrix": "none", "project_document": "compliance"})
        _picked, errors = pf.validate_choices(self.cfg, {"test_matrix": "L2L3", "project_document": "none"})
        self.assertEqual(errors, ["A project document is required"])
        _picked, errors = pf.validate_choices(self.cfg, {})
        self.assertEqual(errors, ["Choose a test matrix", "Choose a project document"])

    def test_legacy_time_estimate_template(self):
        cfg = {"time_estimate_template": str(self.root / "tpl/Time Estimate/TimeEstimates.xlsx")}
        items, groups = pf.specs(cfg)
        self.assertEqual(groups, {})
        created, skipped = pf.copy_files(cfg, self.folder, TOKENS, items)
        self.assertEqual(skipped, [])
        self.assertEqual([Path(p).name for p in created], ["TimeEstimates SO-297037.xlsx"])


class CreateWithProjectFilesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        vault = self.root / "vault"
        vault.mkdir()
        self.cfg = {
            "vault": str(vault),
            "templates_dir": str(ROOT / "templates"),
            "templates_root": str(make_templates(self.root / "tpl")),
            "project_files": example_project_files(),
            "holidays": [],
            "rules_path": str(ROOT / "tracker" / "rules.yaml"),
        }

    def tearDown(self):
        self.tmp.cleanup()

    def entry(self) -> dict:
        email = Email(
            message_id="exact",
            subject="Project Assignment - Exact | SO-296266 | 0207840 | STAR23 | L2",
            sender="APE admin", to="", cc="",
            date=datetime(2026, 11, 6, 10, 1, tzinfo=timezone.utc),
            body_text="Sharepoint Link <https://example.com/exact>\r\n",
        )
        return projects_mod.pending_entry(
            email, matcher.parse_assignment_subject(email.subject), extract.parse_assignment_body(email.body_text)
        )

    def files(self, info) -> list[str]:
        return sorted(p.name for p in Path(info["folder"]).iterdir() if not p.name.endswith(".md"))

    def frontmatter(self, info) -> dict:
        return notes.split_frontmatter(notes.read_text(info["note_path"])[0])[0]

    def test_create_with_choices(self):
        info = projects_mod.create_from_pending(
            self.cfg, self.entry(), choices={"test_matrix": "test_matrix_l2l3", "project_document": "compliance"}
        )
        self.assertEqual(
            self.files(info),
            [
                "APE Custom 0207840 Compliance_V1.0.0.docx",
                "DesignReview_TestMatrix_L2L3 SO-296266.pptx",
                "PartsRequestSO-296266.xlsx",
                "TimeEstimates SO-296266.xlsx",
            ],
        )
        self.assertEqual(info["files_skipped"], [])
        data = self.frontmatter(info)
        self.assertEqual(data["test_matrix"], "L2L3")
        self.assertEqual(data["project_document"], "Compliance")

    def test_create_with_repeat_part_forms(self):
        custom = self.root / "forms" / "Custom Parts"
        custom.mkdir(parents=True)
        (custom / "APE Part 0207840 Compliance_V1.0.2.docx").write_bytes(b"saved")
        self.cfg["compliance_forms"] = {"root": str(self.root / "forms")}
        info = projects_mod.create_from_pending(
            self.cfg, self.entry(), choices={"test_matrix": "none", "project_document": "repeat_forms"}
        )
        self.assertEqual(
            self.files(info),
            ["APE Part 0207840 Compliance_V1.0.2.docx", "PartsRequestSO-296266.xlsx", "TimeEstimates SO-296266.xlsx"],
        )
        self.assertEqual(info["files_skipped"], [])
        self.assertEqual(self.frontmatter(info)["project_document"], "Compliance")
        (custom / "APE Part 0207840 Compliance_V1.0.2.docx").unlink()
        info = projects_mod.create_from_pending(
            self.cfg, self.entry(), "Exact\\SO-296266 again", choices={"test_matrix": "none", "project_document": "repeat_forms"}
        )
        self.assertIn("APE Custom 0207840 Compliance_V1.0.0.docx", self.files(info))
        self.assertEqual(info["files_skipped"], ["repeat part forms: none saved for 0207840 - Compliance template copied"])

    def test_create_with_repeat_forms_picked_in_the_hub(self):
        custom = self.root / "forms" / "Custom Parts"
        custom.mkdir(parents=True)
        (custom / "APE Part 0207840 Compliance_V1.0.2.docx").write_bytes(b"new")
        (custom / "APE Part 0207840 Compliance_V1.0.1.docx").write_bytes(b"old")
        self.cfg["compliance_forms"] = {"root": str(self.root / "forms")}
        choices = {"test_matrix": "none", "project_document": "repeat_forms"}
        info = projects_mod.create_from_pending(
            self.cfg, self.entry(), choices=choices, repeat_files=["APE Part 0207840 Compliance_V1.0.1.docx"]
        )
        self.assertIn("APE Part 0207840 Compliance_V1.0.1.docx", self.files(info))
        self.assertNotIn("APE Part 0207840 Compliance_V1.0.2.docx", self.files(info))
        info = projects_mod.create_from_pending(self.cfg, self.entry(), "Exact\\SO-296266 none", choices=choices, repeat_files=[])
        self.assertIn("APE Custom 0207840 Compliance_V1.0.0.docx", self.files(info))
        self.assertEqual(info["files_skipped"], ["repeat part forms: none selected - Compliance template copied"])

    def test_create_with_no_test_matrix(self):
        info = projects_mod.create_from_pending(
            self.cfg, self.entry(), choices={"test_matrix": "none", "project_document": "apps_plan"}
        )
        self.assertEqual(
            self.files(info),
            ["Applications Development Plan SO-296266.docx", "PartsRequestSO-296266.xlsx", "TimeEstimates SO-296266.xlsx"],
        )
        self.assertEqual(self.frontmatter(info)["test_matrix"], "None")

    def test_unanswered_choice_refuses_before_creating(self):
        with self.assertRaisesRegex(ValueError, "project document"):
            projects_mod.create_from_pending(self.cfg, self.entry(), choices={"test_matrix": "none"})
        self.assertEqual(list(Path(self.cfg["vault"]).iterdir()), [])

    def test_automatic_creation_adds_pick_task(self):
        info = projects_mod.create_from_pending(self.cfg, self.entry())
        self.assertEqual(self.files(info), ["PartsRequestSO-296266.xlsx", "TimeEstimates SO-296266.xlsx"])
        text = notes.read_text(info["note_path"])[0]
        self.assertIn("Choose test matrix and project document on the project page (Project files)", text)
        self.assertNotIn("test_matrix", self.frontmatter(info))


class DocxFillTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_label_value_goes_after_label_and_keeps_barcode(self):
        path = make_docx(
            self.root / "doc.docx",
            PART_PARAGRAPH + DESCRIPTION_PARAGRAPH,
            {"word/styles.xml": b"<styles/>", "word/media/image1.png": b"\x89PNG"},
        )
        before = zipfile.ZipFile(path)
        styles_before = before.read("word/styles.xml")
        image_before = before.read("word/media/image1.png")
        names_before = before.namelist()
        before.close()
        docx_fill.fill(
            path,
            [("part_number", "Part Number:", "0201234"), ("description", "Description:", "Test Carrier")],
        )
        xml = document_xml(path)
        self.assertIn('<w:t xml:space="preserve"> 0201234</w:t>', xml)
        self.assertIn('<w:t xml:space="preserve"> Test Carrier</w:t>', xml)
        self.assertIn("Barcode", xml)
        self.assertLess(xml.index("0201234"), xml.index("Barcode"))
        run = xml[xml.rfind("<w:r>", 0, xml.index("0201234")):xml.find("</w:r>", xml.index("0201234"))]
        self.assertNotIn("<w:b/>", run)
        self.assertNotIn("<w:bCs/>", run)
        self.assertIn('<w:sz w:val="20"/>', run)
        after = zipfile.ZipFile(path)
        self.assertEqual(after.namelist(), names_before)
        self.assertEqual(after.read("word/styles.xml"), styles_before)
        self.assertEqual(after.read("word/media/image1.png"), image_before)
        after.close()

    def test_tag_content_control_is_filled_in_place(self):
        path = make_docx(self.root / "tag.docx", TAG_PARAGRAPH)
        docx_fill.fill(path, [("part_number", "Part Number:", "0201234")])
        xml = document_xml(path)
        self.assertIn("0201234", xml)
        self.assertNotIn("Click here", xml)
        self.assertNotIn("showingPlcHdr", xml)
        self.assertIn("w14:checkbox", xml)

    def test_missing_label_raises(self):
        path = make_docx(self.root / "missing.docx", DESCRIPTION_PARAGRAPH)
        with self.assertRaisesRegex(ValueError, "label not found: Part Number:"):
            docx_fill.fill(path, [("part_number", "Part Number:", "0201234")])

    @unittest.skipUnless(REAL_COMPLIANCE.is_file(), "real compliance template not reachable")
    def test_real_template_keeps_checkboxes(self):
        path = self.root / REAL_COMPLIANCE.name
        path.write_bytes(REAL_COMPLIANCE.read_bytes())
        docx_fill.fill(
            path,
            [("part_number", "Part Number:", "0201234"), ("description", "Description:", "Test Carrier")],
        )
        xml = document_xml(path)
        self.assertIn("0201234", xml)
        self.assertIn("Test Carrier", xml)
        self.assertEqual(xml.count("w14:checkbox"), 18)


class PartComplianceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        folder = self.root / "tpl" / "Generic Test Checklists"
        folder.mkdir(parents=True)
        make_docx(folder / "APE Custom 020XXXX Compliance_V1.0.3.docx", PART_PARAGRAPH + DESCRIPTION_PARAGRAPH)
        self.cfg = {"templates_root": str(self.root / "tpl"), "project_files": example_project_files()}
        self.folder = self.root / "proj"
        self.folder.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def item(self):
        return pf.item_by_id(self.cfg, "compliance")

    def test_specs_carry_per_part_settings(self):
        item = self.item()
        self.assertTrue(item["per_part"])
        self.assertEqual(item["part_name"], "APE Custom {part_number} Compliance_V1.0.0")
        self.assertEqual(item["fill"], {"part_number": "Part Number:", "description": "Description:"})
        self.assertFalse(pf.item_by_id(self.cfg, "apps_plan")["per_part"])
        self.assertEqual(pf.item_by_id(self.cfg, "apps_plan")["fill"], {})

    def test_custom_parts_filters_and_dedupes(self):
        frontmatter = {
            "custom_parts": [
                {"part_number": "0201234", "name": "Carrier"},
                {"part_number": "SK-999", "name": "Not custom"},
                {"part_number": "0201234", "name": "Carrier again"},
                {"part_number": "0207777", "name": "Nest"},
                "junk",
            ]
        }
        self.assertEqual(
            pf.custom_parts(frontmatter),
            [{"part_number": "0201234", "name": "Carrier"}, {"part_number": "0207777", "name": "Nest"}],
        )
        self.assertEqual(pf.custom_parts({}), [])
        self.assertEqual(pf.custom_parts(None), [])

    def test_part_dest_name_uses_part_number(self):
        self.assertEqual(
            pf.part_dest_name(self.item(), TOKENS, {"part_number": "0201234", "name": "Carrier"}),
            "APE Custom 0201234 Compliance_V1.0.0.docx",
        )
        with self.assertRaisesRegex(ValueError, "020 part number"):
            pf.part_dest_name(self.item(), TOKENS, {"part_number": "", "name": "Carrier"})

    def test_ensure_part_file_fills_and_never_overwrites(self):
        part = {"part_number": "0201234", "name": "Test Carrier"}
        path, created = pf.ensure_part_file(self.cfg, self.item(), self.folder, TOKENS, part)
        self.assertTrue(created)
        self.assertEqual(path.name, "APE Custom 0201234 Compliance_V1.0.0.docx")
        xml = document_xml(path)
        self.assertIn("0201234", xml)
        self.assertIn("Test Carrier", xml)
        path.write_bytes(b"edited")
        again, created = pf.ensure_part_file(self.cfg, self.item(), self.folder, TOKENS, part)
        self.assertFalse(created)
        self.assertEqual(again.read_bytes(), b"edited")
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ["APE Custom 0201234 Compliance_V1.0.0.docx"])

    def test_ensure_part_file_skips_empty_name(self):
        path, created = pf.ensure_part_file(
            self.cfg, self.item(), self.folder, TOKENS, {"part_number": "0201234", "name": ""}
        )
        self.assertTrue(created)
        xml = document_xml(path)
        self.assertIn("0201234", xml)
        self.assertIn("Description: ", xml)

    def test_status_lists_parts(self):
        rows = pf.status(
            self.cfg,
            self.folder,
            TOKENS,
            {"project_document": "Compliance", "custom_parts": [{"part_number": "0201234", "name": "Carrier"}]},
        )
        row = next(row for row in rows if row.get("item") == "compliance")
        self.assertEqual(
            row["parts"],
            [
                {
                    "part_number": "0201234",
                    "name": "Carrier",
                    "file": "APE Custom 0201234 Compliance_V1.0.0.docx",
                    "exists": False,
                }
            ],
        )
        self.assertEqual(row["file"], "APE Custom 0201234 Compliance_V1.0.0.docx")


class ProjectFilesHubTests(unittest.TestCase):
    """Hub endpoints, reusing the fixture project from test_file_templates."""

    build_app_base = FileTemplateTests.build_app
    project = FileTemplateTests.project
    snapshot = FileTemplateTests.snapshot
    templates = FileTemplateTests.templates

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.vault = self.root / "vault"
        self.vault.mkdir()
        self.folder = self.vault / "Acme SO-1 0207000"
        self.folder.mkdir()
        self.note = self.folder / "Acme SO-1 0207000.md"
        self.note.write_text(NOTE_TEXT, encoding="utf-8")
        self.source = self.root / "unused.xlsx"
        self.source.write_bytes(b"x")
        self.tpl = make_templates(self.root / "tpl")
        self.state_path = self.root / "state.json"
        self.snapshot_path = self.root / "snapshot.json"
        self.config_path = self.root / "config.yaml"
        self.launched = []
        self.app = self.build_app("file:test_matrix")

    def tearDown(self):
        self.tmp.cleanup()

    def build_app(self, launch: str):
        app = self.build_app_base(launch=launch)
        cfg = yaml.safe_load(self.config_path.read_text(encoding="utf-8"))
        cfg["templates_root"] = str(self.tpl)
        cfg["project_files"] = example_project_files()
        cfg["templates_dir"] = str(ROOT / "templates")
        self.config_path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
        app = create_app(self.config_path, port=8765, no_refresh=True, runner=lambda: 0)
        app.testing = True
        app.config["LAUNCHER"] = self.launched.append
        return app

    def post(self, url: str, payload: dict):
        headers = dict(HOST)
        headers["X-Hub-Token"] = self.app.config["HUB_TOKEN"]
        headers["Origin"] = ORIGIN
        return self.app.test_client().post(url, json=payload, headers=headers)

    def launch(self):
        return self.post("/api/task/launch", {"key": "0207000", "task_id": "parts_for_testing"})

    def test_page_shows_project_files_panel(self):
        html = self.app.test_client().get("/p/0207000", headers=HOST).get_data(as_text=True)
        self.assertIn("Project files", html)
        self.assertIn("TimeEstimates SO-1.xlsx", html)
        self.assertIn('data-group="project_document"', html)

    def test_open_creates_then_reuses(self):
        response = self.post("/api/projects/files/open", {"key": "0207000", "item": "time_estimate"})
        self.assertEqual(response.status_code, 200)
        dest = self.folder / "TimeEstimates SO-1.xlsx"
        self.assertEqual(response.get_json()["created"], [str(dest)])
        dest.write_bytes(b"edited")
        response = self.post("/api/projects/files/open", {"key": "0207000", "item": "time_estimate"})
        self.assertEqual(response.get_json()["existing"], [str(dest)])
        self.assertEqual(dest.read_bytes(), b"edited")
        self.assertEqual(self.launched, [str(dest), str(dest)])

    def test_task_launch_needs_choice_then_opens_it(self):
        response = self.launch()
        self.assertEqual(response.status_code, 400)
        self.assertIn("Choose a test matrix", response.get_json()["error"])
        response = self.post("/api/projects/files/choose", {"key": "0207000", "group": "test_matrix", "option": "L1Carrier"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("test_matrix: L1Carrier", self.note.read_text(encoding="utf-8"))
        response = self.launch()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["launched"], str(self.folder / "DesignReview_TestMatrix_L1Carrier SO-1.pptx"))

    def test_none_choice(self):
        self.post("/api/projects/files/choose", {"key": "0207000", "group": "test_matrix", "option": "none"})
        response = self.launch()
        self.assertEqual(response.status_code, 400)
        self.assertIn("None", response.get_json()["error"])
        response = self.post("/api/projects/files/choose", {"key": "0207000", "group": "project_document", "option": "none"})
        self.assertEqual(response.status_code, 400)

    def test_create_endpoint_requires_choices(self):
        payload = {"customer": "Beta", "so": "SO-77", "project_no": "0201111"}
        response = self.post("/api/projects/create", payload)
        self.assertEqual(response.status_code, 400)
        payload["choices"] = {"test_matrix": "none", "project_document": "compliance"}
        response = self.post("/api/projects/create", payload)
        self.assertEqual(response.status_code, 200, response.get_json())
        data = response.get_json()
        self.assertEqual(data["files_skipped"], [])
        names = sorted(p.name for p in Path(data["folder"]).iterdir())
        self.assertIn("APE Custom 0201111 Compliance_V1.0.0.docx", names)

    def touch(self, *names):
        for offset, name in enumerate(names):
            path = self.folder / name
            path.write_bytes(b"old")
            os.utime(path, (time.time() - 1000 + offset, time.time() - 1000 + offset))

    def test_open_uses_pre_hub_file_instead_of_creating(self):
        self.touch("TimeEstimates_Acme_SO-1.xlsx")
        response = self.post("/api/projects/files/open", {"key": "0207000", "item": "time_estimate"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["created"], [])
        self.assertEqual(self.launched, [str(self.folder / "TimeEstimates_Acme_SO-1.xlsx")])
        self.assertFalse((self.folder / "TimeEstimates SO-1.xlsx").exists())

    def test_several_compliance_pages_ask_which(self):
        self.touch("APE Custom 0207000-001 Compliance_V1.0.0.docx", "APE Custom 0207000-002 Compliance_V1.0.0.docx")
        response = self.post("/api/projects/files/open", {"key": "0207000", "item": "project_document"})
        self.assertEqual(response.status_code, 400)
        files = [entry["name"] for entry in response.get_json()["choose_files"]]
        self.assertEqual(len(files), 2)
        self.assertEqual(self.launched, [])
        response = self.post("/api/projects/files/open", {"key": "0207000", "item": "project_document", "file": files[1]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.launched, [str(self.folder / files[1])])
        self.assertIn("project_document: Compliance", self.note.read_text(encoding="utf-8"))
        response = self.post("/api/projects/files/open", {"key": "0207000", "item": "project_document", "file": "../x.docx"})
        self.assertEqual(response.status_code, 404)

    def test_create_new_from_picker(self):
        self.touch("DesignReview_TestMatrix_L1Carrier.pptx", "DesignReview_TestMatrix_L2L3.pptx")
        self.assertIn("choose_files", self.launch().get_json())
        self.post("/api/projects/files/choose", {"key": "0207000", "group": "test_matrix", "option": "L2L3"})
        response = self.post("/api/task/launch", {"key": "0207000", "task_id": "parts_for_testing", "create": True})
        self.assertEqual(response.status_code, 200)
        self.assertTrue((self.folder / "DesignReview_TestMatrix_L2L3 SO-1.pptx").is_file())

    def test_single_match_fills_group_choice(self):
        self.touch("DesignReview_TestMatrix_L2L3.pptx")
        response = self.launch()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["launched"], str(self.folder / "DesignReview_TestMatrix_L2L3.pptx"))
        self.assertIn("test_matrix: L2L3", self.note.read_text(encoding="utf-8"))

    def test_link_existing_file(self):
        self.touch("Test Plan Matrix.pptx", "DesignReview_TestMatrix_L1Carrier.pptx")
        response = self.post("/api/projects/files/link", {"key": "0207000", "item": "test_matrix", "file": "Test Plan Matrix.pptx"})
        self.assertEqual(response.status_code, 200)
        response = self.launch()
        self.assertEqual(response.get_json()["launched"], str(self.folder / "Test Plan Matrix.pptx"))
        html = self.app.test_client().get("/p/0207000", headers=HOST).get_data(as_text=True)
        self.assertIn("(linked)", html)
        self.assertEqual(self.post("/api/projects/files/link", {"key": "0207000", "item": "test_matrix", "file": "nope.pptx"}).status_code, 404)
        self.post("/api/projects/files/link", {"key": "0207000", "item": "test_matrix", "file": ""})
        self.assertNotIn("files:", self.note.read_text(encoding="utf-8"))

    def test_folder_file_open_and_reveal(self):
        self.touch("notes.txt")
        revealed = []
        self.app.config["REVEALER"] = revealed.append
        self.assertEqual(self.post("/api/projects/folder_file/open", {"key": "0207000", "name": "notes.txt"}).status_code, 200)
        self.assertEqual(self.launched, [str(self.folder / "notes.txt")])
        self.post("/api/projects/folder_file/open", {"key": "0207000", "name": "notes.txt", "reveal": True})
        self.assertEqual(revealed, [str(self.folder / "notes.txt")])
        (self.root / "secret.txt").write_text("x")
        for name in ("../secret.txt", "..\\secret.txt", str(self.root / "secret.txt"), "", "missing.txt"):
            self.assertEqual(self.post("/api/projects/folder_file/open", {"key": "0207000", "name": name}).status_code, 404, name)
        html = self.app.test_client().get("/p/0207000", headers=HOST).get_data(as_text=True)
        self.assertIn('data-action="folder-file-open" data-key="0207000" data-name="notes.txt"', html)

    def test_open_folder_goes_through_front_opener(self):
        opened = []
        self.app.config["FOLDER_OPENER"] = opened.append
        response = self.post("/api/open", {"key": "0207000", "what": "folder"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(opened, [str(self.folder)])


class MatchRankingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        self.cfg = {"templates_root": "", "project_files": example_project_files()}

    def tearDown(self):
        self.tmp.cleanup()

    def files(self, *names):
        for offset, name in enumerate(names):
            (self.folder / name).write_bytes(b"x")
            os.utime(self.folder / name, (1000 + offset, 1000 + offset))

    def matches(self, item_id, numbers=("SO-287049",)):
        item = pf.item_by_id(self.cfg, item_id)
        return pf.find_matches(self.cfg, item, self.folder, pf.tokens_for("AbbVie", list(numbers)), numbers)

    def test_real_name_styles(self):
        self.files(
            "TimeEstimates_[Customer]_[SO#].xlsx",
            "Time Estimates BlueRock SO-287049.xlsx",
            "PartsRequestSO#.xlsx",
            "PartsRequest_AbbVie_SO-287049.xlsx",
            "LineItemsNeeded_AbbVie_SO-287049.xlsx",
            "DesignReview_TestMatrix_Abbvie-SO-287049.pptx",
            "DesignReview_TestMatrix_L2L3.pptx",
            "APE Custom Part 0207382 Compliance_V1.0.0.docx",
            "AppsPlan_AbbVie_SO-287049.docx",
            "Apps Plan Squibb SO-053010.docx",
            "~$Estimates_AbbVie.xlsx",
        )
        self.assertEqual(self.matches("time_estimate"), ["Time Estimates BlueRock SO-287049.xlsx", "TimeEstimates_[Customer]_[SO#].xlsx"])
        self.assertEqual(self.matches("parts_request"), ["PartsRequest_AbbVie_SO-287049.xlsx", "PartsRequestSO#.xlsx"])
        self.assertEqual(self.matches("test_matrix_l2l3"), ["DesignReview_TestMatrix_L2L3.pptx"])
        self.assertEqual(self.matches("test_matrix_l1"), [])
        self.assertEqual(self.matches("compliance"), ["APE Custom Part 0207382 Compliance_V1.0.0.docx"])
        self.assertEqual(self.matches("apps_plan"), ["AppsPlan_AbbVie_SO-287049.docx", "Apps Plan Squibb SO-053010.docx"])

    def test_ranking_number_then_version_then_newest(self):
        self.files(
            "TimeEstimates_Amgen_QTE-052928_V2.xlsx",
            "TimeEstimates_Amgen_QTE-052928.xlsx",
            "TimeEstimates SO-287049.xlsx",
        )
        self.assertEqual(
            self.matches("time_estimate", ("SO-287049", "QTE-052928")),
            ["TimeEstimates_Amgen_QTE-052928_V2.xlsx", "TimeEstimates SO-287049.xlsx", "TimeEstimates_Amgen_QTE-052928.xlsx"],
        )

    def test_match_can_be_turned_off(self):
        self.files("TimeEstimates_x.xlsx")
        self.cfg["project_files"]["files"][0]["match"] = []
        self.assertEqual(self.matches("time_estimate"), [])


if __name__ == "__main__":
    unittest.main()
