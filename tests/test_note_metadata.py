from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

import yaml
from openpyxl import Workbook

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tracker import notes
from tracker import state as state_mod
from tracker.hub.app import create_app
from tracker.models import Project
from tracker.sources import ape_sheet
from tracker.tracker import migrate_user_links, note_updates

HOST = {"Host": "127.0.0.1:8765"}
ORIGIN = "http://127.0.0.1:8765"
NOTE_TEXT = """---
project_no: "0207000"
so: []
qte: ["QTE-1"]
customer: "Acme"
level: "L1"
stage: "Pre-Fabrication"
assigned: "2026-11-02"
sharepoint: "https://example.com/sp"
cpr: ""
rmt: ""
ship_date: "2026-12-01"
design_need_by: ""
team: ["A B"]
---

**TO DO:** (Mark done items with #)

keep this body
"""


def frontmatter(path: Path) -> dict:
    data, _raw, _body = notes.split_frontmatter(notes.read_text(path)[0])
    return data


class MergeFrontmatterTests(unittest.TestCase):
    def test_ape_keys_fill_when_empty_and_keep_user_edits(self):
        merged = notes.merge_frontmatter(
            {"project_manager": "", "mechanical_engineer": "User ME"},
            {"project_manager": "Pat M", "mechanical_engineer": "Sheet ME", "lab": "Lab 1"},
        )
        self.assertEqual(merged["project_manager"], "Pat M")
        self.assertEqual(merged["mechanical_engineer"], "User ME")
        self.assertEqual(merged["lab"], "Lab 1")

    def test_not_applicable_is_kept_for_every_key(self):
        data = {
            "sharepoint": "n/a",
            "cpr": "N/A",
            "design_review": "n/a",
            "project_manager": "n/a",
        }
        merged = notes.merge_frontmatter(
            data,
            {
                "sharepoint": "https://example.com/sp",
                "cpr": "https://example.com/cpr",
                "design_review": "https://example.com/dr",
                "project_manager": "Pat M",
            },
        )
        self.assertEqual(merged["sharepoint"], "n/a")
        self.assertEqual(merged["cpr"], "N/A")
        self.assertEqual(merged["design_review"], "n/a")
        self.assertEqual(merged["project_manager"], "n/a")

    def test_other_links_union_dedupe_and_title_collision(self):
        merged = notes.merge_frontmatter(
            {"other_links": {"Deck": "https://x/deck", "Sheet": "https://x/sheet"}},
            {
                "other_links": {
                    "Deck": "https://x/deck2",
                    "Sheet": "https://x/sheet",
                    "Notes": "https://x/notes",
                }
            },
        )
        self.assertEqual(
            merged["other_links"],
            {
                "Deck": "https://x/deck",
                "Sheet": "https://x/sheet",
                "Deck (2)": "https://x/deck2",
                "Notes": "https://x/notes",
            },
        )

    def test_other_links_ignores_non_dict_existing(self):
        merged = notes.merge_frontmatter({"other_links": "junk"}, {"other_links": {"Deck": "https://x/deck"}})
        self.assertEqual(merged["other_links"], {"Deck": "https://x/deck"})

    def test_key_order_puts_new_keys_after_team(self):
        merged = notes.merge_frontmatter(
            {"customer": "Acme", "team": ["A B"], "zzz": "keep"},
            {"project_manager": "Pat M", "other_links": {"Deck": "https://x/deck"}},
        )
        self.assertEqual(list(merged), ["customer", "team", "project_manager", "other_links", "zzz"])

    def test_custom_parts_are_kept_untouched(self):
        parts = [{
            "part_number": "0207852-001",
            "ape_id": "APE-48502-001",
            "name": "Adapter",
            "qty": 2,
            "so_status": "Match",
        }]
        merged = notes.merge_frontmatter(
            {"customer": "Acme", "custom_parts": parts},
            {"project_manager": "Pat M"},
        )
        self.assertEqual(merged["custom_parts"], parts)
        self.assertEqual(list(merged), ["customer", "project_manager", "custom_parts"])


class SetFrontmatterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_apply_update_keeps_custom_parts(self):
        path = self.root / "note.md"
        path.write_text(
            NOTE_TEXT.replace(
                'team: ["A B"]\n',
                'team: ["A B"]\ncustom_parts:\n- part_number: \'0207852-001\'\n  qty: 2\n',
            ),
            encoding="utf-8",
        )
        changed, _diff = notes.apply_update(path, {"project_no": "0207846"}, [], date(2026, 11, 6))
        self.assertTrue(changed)
        data = frontmatter(path)
        self.assertEqual(data["custom_parts"], [{"part_number": "0207852-001", "qty": 2}])

    def test_preserves_body_crlf_and_bom(self):
        path = self.root / "note.md"
        body = "**TO DO:** (Mark done items with #)\r\n\r\nkeep this body\r\n"
        path.write_bytes(b"\xef\xbb\xbf" + ('---\r\ncustomer: "Acme"\r\n---\r\n' + body).encode("utf-8"))
        changed, data = notes.set_frontmatter(path, lambda fm: fm.__setitem__("cpr", "https://x/cpr"))
        self.assertTrue(changed)
        self.assertEqual(data["cpr"], "https://x/cpr")
        raw = path.read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        self.assertIn(b"\r\n", raw)
        text = raw[3:].decode("utf-8")
        self.assertTrue(text.endswith(body))
        self.assertEqual(frontmatter(path)["cpr"], "https://x/cpr")

    def test_no_write_when_unchanged(self):
        path = self.root / "note.md"
        path.write_text(NOTE_TEXT, encoding="utf-8")
        before = path.read_bytes()
        changed, _data = notes.set_frontmatter(path, lambda fm: None)
        self.assertFalse(changed)
        self.assertEqual(path.read_bytes(), before)

    def test_creates_frontmatter_when_absent(self):
        path = self.root / "note.md"
        path.write_text("**TO DO:** (Mark done items with #)\n\nbody line\n", encoding="utf-8")
        changed, _data = notes.set_frontmatter(path, lambda fm: fm.__setitem__("cpr", "https://x/cpr"))
        self.assertTrue(changed)
        text = path.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\n"))
        self.assertTrue(text.endswith("**TO DO:** (Mark done items with #)\n\nbody line\n"))
        self.assertEqual(frontmatter(path)["cpr"], "https://x/cpr")


class MissingLinksTests(unittest.TestCase):
    def test_empty_keys_are_missing_and_na_is_not(self):
        data = {"sharepoint": "https://x/sp", "cpr": "", "rmt": "n/a", "design_review": None}
        self.assertEqual(
            notes.missing_links(data, ["sharepoint", "cpr", "rmt", "design_review"]),
            ["cpr", "design_review"],
        )

    def test_default_expected_links(self):
        self.assertEqual(notes.EXPECTED_LINKS, ["sharepoint", "cpr", "rmt", "design_review"])


class NoteUpdatesTests(unittest.TestCase):
    def setUp(self):
        self.project = Project(folder="C:/vault/Acme SO-1", name="Acme SO-1", customer="Acme", project_no="0207000", so=["SO-1"])

    def test_ape_names_are_mapped(self):
        updates = note_updates(
            self.project,
            {},
            {
                "pm_name": "Pat M",
                "pm": "PM",
                "me_name": "Mary E",
                "me": "ME",
                "ae_name": "Al E",
                "ae": "AE",
                "support_name": "Sam S",
                "support": "SS",
                "sales_manager": "Sally R",
                "instrument": "STAR",
                "project_id": "P-1",
                "lab": "Lab 2",
            },
            {},
            "L1",
            "Design",
        )
        self.assertEqual(updates["project_manager"], "Pat M")
        self.assertEqual(updates["mechanical_engineer"], "Mary E")
        self.assertEqual(updates["automation_engineer"], "Al E")
        self.assertEqual(updates["support"], "Sam S")
        self.assertEqual(updates["sales_rep"], "Sally R")
        self.assertEqual(updates["instrument"], "STAR")
        self.assertEqual(updates["ape_project_id"], "P-1")
        self.assertEqual(updates["lab"], "Lab 2")

    def test_ship_date_and_project_page_fall_back_to_the_sheet(self):
        updates = note_updates(
            self.project,
            {"ship_date": "", "sharepoint": ""},
            {"ship_date": "2026-12-15", "project_page": "https://x/page"},
            {},
            "L1",
            "Design",
        )
        self.assertEqual(updates["ship_date"], "2026-12-15")
        self.assertEqual(updates["sharepoint"], "https://x/page")

    def test_email_values_win_over_the_sheet(self):
        updates = note_updates(
            self.project,
            {"ship_date": "2026-12-01", "sharepoint": "https://x/email", "links": [{"title": "Deck", "url": "https://x/deck"}]},
            {"ship_date": "2026-12-15", "project_page": "https://x/page"},
            {},
            "L1",
            "Design",
        )
        self.assertEqual(updates["ship_date"], "2026-12-01")
        self.assertEqual(updates["sharepoint"], "https://x/email")
        self.assertNotIn("links", updates)


class ApeSheetLinkTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def workbook(self) -> Path:
        path = self.root / "sheet.xlsx"
        wb = Workbook()
        ws = wb.active
        ws.title = "Active Projects"
        ws.append(["Customer", "Sales Order #", "SK# & Project Page Link"])
        rows = [
            ("Moderna", "SO-281090", "SO-281090", "../../../Project%20Database/Forms/AllItems.aspx?id=X"),
            ("Acme", "SO-1", "SO-1", "https://example.com/abs"),
            ("Beta", "SO-2", "SO-2", "../:f:/s/RNOAPE/abc"),
            ("Gamma", "SO-3", "SO-3", "../../Standardization_Project_1_5833/default.aspx"),
        ]
        for index, (customer, so, sk, link) in enumerate(rows, start=2):
            ws.cell(row=index, column=1, value=customer)
            ws.cell(row=index, column=2, value=so)
            ws.cell(row=index, column=3, value=sk).hyperlink = link
        wb.save(path)
        return path

    def test_project_page_links_are_resolved(self):
        cfg = {"ape_sheet": {"url": "https://hamiltonmarketing.sharepoint.com/:x:/s/RNOAPE/xyz"}}
        rows, _names = ape_sheet._read(self.workbook(), cfg)
        pages = {row["customer"]: row["project_page"] for row in rows}
        self.assertEqual(
            pages["Moderna"],
            "https://hamiltonmarketing.sharepoint.com/sites/RNOAPE/Project%20Database/Forms/AllItems.aspx?id=X",
        )
        self.assertEqual(pages["Acme"], "https://example.com/abs")
        self.assertEqual(pages["Beta"], "https://hamiltonmarketing.sharepoint.com/f:/s/RNOAPE/abc")
        self.assertEqual(pages["Gamma"], "")

    def test_link_base_override_and_missing_host(self):
        cfg = {"ape_sheet": {"url": "https://example.com/:x:/s/OTHER/x", "link_base": "https://hamiltonmarketing.sharepoint.com/sites/RNOAPE"}}
        self.assertEqual(ape_sheet._link_parts(cfg), ("https://hamiltonmarketing.sharepoint.com", "RNOAPE"))
        self.assertEqual(ape_sheet._link_parts({"ape_sheet": {}}), ("", ""))
        self.assertEqual(ape_sheet.resolve_link("Project%20Database/x", "", "RNOAPE"), "")

    def test_broken_workbook_never_breaks_reading(self):
        path = self.root / "broken.xlsx"
        path.write_bytes(b"not a zip")
        self.assertEqual(ape_sheet._sheet_hyperlinks(path), {})


class HubLinkTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.vault = self.root / "vault"
        self.vault.mkdir()
        self.folder = self.vault / "Acme SO-1 0207000"
        self.folder.mkdir()
        self.note = self.folder / "Acme SO-1 0207000.md"
        self.note.write_text(NOTE_TEXT, encoding="utf-8")
        self.state_path = self.root / "state.json"
        self.snapshot_path = self.root / "snapshot.json"
        self.config_path = self.root / "config.yaml"
        cfg = {
            "vault": str(self.vault),
            "exclude_folders": ["General"],
            "state_path": str(self.state_path),
            "snapshot_path": str(self.snapshot_path),
            "log_path": str(self.root / "last_run.log"),
            "backup_root": str(self.root / "backups"),
            "templates_dir": str(self.root / "templates"),
            "rules_path": str(ROOT / "tracker" / "rules.yaml"),
            "hub": {"port": 8765, "refresh_minutes": 15, "toast": False},
        }
        (self.root / "templates").mkdir()
        self.config_path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
        self.state_path.write_text(json.dumps({"pending": {}, "user_links": {}}), encoding="utf-8")
        self.snapshot_path.write_text(json.dumps(self.snapshot()), encoding="utf-8")
        self.app = create_app(self.config_path, port=8765, no_refresh=True, runner=lambda: 0)
        self.app.testing = True
        self.client = self.app.test_client()
        self.token = self.app.config["HUB_TOKEN"]

    def tearDown(self):
        self.tmp.cleanup()

    def snapshot(self) -> dict:
        return {
            "generated": "2026-11-10T06:30:00-08:00",
            "today": "2026-11-10",
            "projects": [
                {
                    "key": "0207000",
                    "name": "Acme SO-1 0207000",
                    "folder": str(self.folder),
                    "note_path": str(self.note),
                    "customer": "Acme",
                    "project_no": "0207000",
                    "so": [],
                    "qte": ["QTE-1"],
                    "level": "L1",
                    "stage": "Pre-Fabrication",
                    "assigned": "2026-11-02",
                    "ship_date": "2026-12-01",
                    "design_need_by": "",
                    "sharepoint": "https://example.com/sp",
                    "cpr": "",
                    "rmt": "",
                    "team": ["A B"],
                    "links": [{"title": "Deck", "url": "https://example.com/deck.pptx"}],
                    "triggers": {},
                    "tasks": [],
                    "emails": [],
                }
            ],
            "pending": [],
            "unmatched": [],
        }

    def post(self, url: str, payload: dict):
        headers = dict(HOST)
        headers["X-Hub-Token"] = self.token
        headers["Origin"] = ORIGIN
        return self.client.post(url, json=payload, headers=headers)

    def test_typed_add_writes_the_note(self):
        response = self.post(
            "/api/links/add",
            {"key": "0207000", "type": "cpr", "url": "https://example.com/cpr"},
        )
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertEqual(frontmatter(self.note)["cpr"], "https://example.com/cpr")

    def test_conflict_then_replace_moves_the_old_design_review(self):
        self.post("/api/links/add", {"key": "0207000", "type": "design_review", "url": "https://example.com/dr1"})
        conflict = self.post(
            "/api/links/add", {"key": "0207000", "type": "design_review", "url": "https://example.com/dr2"}
        )
        self.assertEqual(conflict.status_code, 409)
        payload = conflict.get_json()
        self.assertEqual((payload["error"], payload["current"], payload["label"]), ("exists", "https://example.com/dr1", "Design review"))
        self.assertEqual(frontmatter(self.note)["design_review"], "https://example.com/dr1")

        replaced = self.post(
            "/api/links/add",
            {"key": "0207000", "type": "design_review", "url": "https://example.com/dr2", "replace": True},
        )
        self.assertEqual(replaced.status_code, 200)
        data = frontmatter(self.note)
        self.assertEqual(data["design_review"], "https://example.com/dr2")
        self.assertEqual(data["previous_dr"], ["https://example.com/dr1"])

    def test_other_type_and_legacy_payload(self):
        self.post("/api/links/add", {"key": "0207000", "type": "other", "title": "Deck", "url": "https://example.com/deck"})
        self.assertEqual(frontmatter(self.note)["other_links"], {"Deck": "https://example.com/deck"})
        self.post("/api/links/add", {"key": "0207000", "title": "Sheet", "url": "https://example.com/sheet"})
        self.assertEqual(
            frontmatter(self.note)["other_links"],
            {"Deck": "https://example.com/deck", "Sheet": "https://example.com/sheet"},
        )

    def test_remove_typed_and_other(self):
        self.post("/api/links/add", {"key": "0207000", "type": "cpr", "url": "https://example.com/cpr"})
        self.post("/api/links/add", {"key": "0207000", "type": "other", "title": "Deck", "url": "https://example.com/deck"})
        removed = self.post("/api/links/remove", {"key": "0207000", "link_key": "cpr", "url": "https://example.com/cpr"})
        self.assertEqual(removed.status_code, 200)
        self.assertEqual(frontmatter(self.note)["cpr"], "")
        removed = self.post(
            "/api/links/remove",
            {"key": "0207000", "link_key": "other_links", "item": "Deck", "url": "https://example.com/deck"},
        )
        self.assertEqual(removed.status_code, 200)
        self.assertNotIn("other_links", frontmatter(self.note))

    def test_project_page_shows_note_links_and_missing_box(self):
        self.post("/api/links/add", {"key": "0207000", "type": "cpr", "url": "https://example.com/cpr"})
        html = self.client.get("/p/0207000", headers=HOST).get_data(as_text=True)
        self.assertIn("Missing links", html)
        self.assertIn("Risk &amp; Issues (RMT)", html)
        self.assertIn("https://example.com/cpr", html)
        self.assertIn('data-link-key="cpr"', html)
        self.assertIn("Found in email (not saved)", html)
        self.assertIn("https://example.com/deck.pptx", html)


class MigrateUserLinksTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.note = self.root / "Acme SO-1 0207000.md"
        self.note.write_text(NOTE_TEXT, encoding="utf-8")
        self.project = Project(
            folder=str(self.root), name="Acme SO-1 0207000", note_path=str(self.note), project_no="0207000"
        )
        self.stored = {"user_links": {"0207000": [{"title": "Deck", "url": "https://example.com/deck"}]}}

    def tearDown(self):
        self.tmp.cleanup()

    def test_copies_links_and_is_idempotent(self):
        migrated, messages = migrate_user_links([self.project], self.stored)
        self.assertEqual(len(messages), 1)
        self.assertIn("0207000", migrated)
        self.assertEqual(frontmatter(self.note)["other_links"], {"Deck": "https://example.com/deck"})
        self.assertEqual(self.stored["user_links"]["0207000"][0]["url"], "https://example.com/deck")

        again, messages = migrate_user_links([self.project], dict(self.stored, user_links_migrated=migrated))
        self.assertEqual(messages, [])
        self.assertEqual(again, migrated)
        self.assertEqual(frontmatter(self.note)["other_links"], {"Deck": "https://example.com/deck"})

    def test_dry_run_reports_without_writing(self):
        before = self.note.read_bytes()
        migrated, messages = migrate_user_links([self.project], self.stored, dry_run=True)
        self.assertEqual(len(messages), 1)
        self.assertIn("0207000", migrated)
        self.assertEqual(self.note.read_bytes(), before)

    def test_state_defaults_include_the_marker(self):
        self.assertEqual(state_mod.EMPTY["user_links_migrated"], {})
        path = self.root / "state.json"
        path.write_text(json.dumps({"pending": {}}), encoding="utf-8")
        self.assertEqual(state_mod.load(path)["user_links_migrated"], {})


if __name__ == "__main__":
    unittest.main()
