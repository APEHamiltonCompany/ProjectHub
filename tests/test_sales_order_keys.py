"""Projects are keyed by Sales Order: two orders that share a 020 part number stay two projects."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tracker import matcher, notes
from tracker import rules as rules_mod
from tracker import tracker as tracker_mod
from tracker.hub.app import create_app
from tracker.models import Email, Project
from tracker.sources import ape_sheet
from tests.test_hub import HOST, ORIGIN

RULES = ROOT / "tracker" / "rules.yaml"


def mail(subject: str, body: str = "") -> Email:
    return Email(
        message_id="m-" + subject, subject=subject, sender="pm@example.com", to="", cc="",
        date=datetime(2026, 11, 6, tzinfo=timezone.utc), body_text=body,
    )


def japan() -> Project:
    return Project(folder="/v/Hamilton Japan/SO-294254", name="SO-294254", customer="Hamilton Japan",
                   project_no="0207353", so=["SO-294254"])


def veracyte() -> Project:
    return Project(folder="/v/Veracyte/SO-299992", name="SO-299992", customer="Veracyte",
                   project_no="0207353", so=["SO-299992"])


class KeyTests(unittest.TestCase):
    def test_key_is_the_sales_order(self):
        self.assertEqual((japan().key, veracyte().key), ("SO-294254", "SO-299992"))
        self.assertEqual(Project(folder="x", name="Acme_0207001", project_no="0207001").key, "0207001")
        self.assertEqual(Project(folder="x", name="QTE-054686", qte=["QTE-054686"], project_no="0207001").key, "QTE-054686")

    def test_clashing_folders_get_qualified_keys(self):
        quest = Project(folder="/v/Quest_0207270", name="Quest_0207270", project_no="0207270")
        udx = Project(folder="/v/UDX_0207270", name="UDX_0207270", project_no="0207270")
        clashes = matcher.assign_keys([quest, udx], "/v")
        self.assertEqual((quest.key, udx.key), ("0207270 (Quest_0207270)", "0207270 (UDX_0207270)"))
        self.assertEqual(clashes, [{"number": "0207270", "folders": ["Quest_0207270", "UDX_0207270"]}])

    def test_archived_keep_their_key(self):
        old = Project(folder="/v/Neo/SO-288125", name="SO-288125", so=["SO-288125"], project_no="0205423", archived=True)
        matcher.assign_keys([old], "/v", {str(old.folder): "0205423"})
        self.assertEqual(old.key, "0205423")


class MatchingTests(unittest.TestCase):
    def test_emails_match_by_sales_order(self):
        index = matcher.build_index([japan(), veracyte()])
        self.assertEqual(matcher.match_email(mail("Kickoff | Veracyte | SO-299992 | 0207353"), index)[0].key, "SO-299992")
        # the 020 number alone names no project when two active projects share it
        self.assertIsNone(matcher.match_email(mail("Question about 0207353"), index)[0])

    def test_active_wins_over_archived_for_020(self):
        old = Project(folder="/v/Old", name="Old", project_no="0207353", so=["SO-200000"], archived=True)
        index = matcher.build_index([old, japan()])
        self.assertEqual(matcher.match_email(mail("Question about 0207353"), index)[0].key, "SO-294254")
        index = matcher.build_index([old])
        self.assertEqual(matcher.match_email(mail("Question about 0207353"), index)[0].key, "SO-200000")

    def test_new_order_with_known_020_is_not_given_to_the_old_project(self):
        index = matcher.build_index([japan()])
        email = mail("Project Assignment - Veracyte | SO-299992 | 0207353 | X | L1")
        self.assertIsNone(tracker_mod.email_project(email, index, True, set()))
        self.assertIsNone(tracker_mod.email_project(mail("Kickoff SO-299992 0207353"), index, False, {"SO-299992"}))

    def test_same_order(self):
        self.assertFalse(matcher.same_order({"so": {"SO-299992"}, "project_no": {"0207353"}}, matcher.project_numbers([japan()])))
        self.assertTrue(matcher.same_order({"so": set(), "project_no": {"0207353"}}, matcher.project_numbers([japan()])))

    def test_sheet_rows_with_shared_020_need_the_sales_order(self):
        rows = [
            {"keys": {"so": ["SO-299992"], "qte": [], "project_no": ["0207353"]}, "tab": "Active", "id": "PRJ-009079-10"},
            {"keys": {"so": ["SO-294254"], "qte": [], "project_no": ["0207353"]}, "tab": "Active", "id": "PRJ-009112"},
        ]
        found = ape_sheet.match(rows, [japan(), veracyte()])
        self.assertEqual(found["SO-299992"]["id"], "PRJ-009079-10")
        self.assertEqual(found["SO-294254"]["id"], "PRJ-009112")


class MigrationTests(unittest.TestCase):
    def test_state_moves_to_new_keys(self):
        previous = {"0207353": {"folder": "/v/Hamilton Japan/SO-294254"}, "0207612": {"folder": "/v/Bayer/SO-283791"}}
        bayer = Project(folder="/v/Bayer/SO-283791", name="SO-283791", project_no="0207612", so=["SO-283791"])
        aliases, shared = tracker_mod.key_aliases([japan(), veracyte(), bayer], previous)
        self.assertEqual(aliases, {"0207353": "SO-294254", "0207612": "SO-283791"})
        self.assertEqual(shared, ["0207353"])
        state = {
            "projects": {"0207353": {"kickoff": "2026-11-06"}},
            "user_links": {"0207612": [{"url": "https://x"}]},
            "tick_log": [{"key": "0207612", "task_id": "p0207612-x"}],
            "timesheet_edits": {"key:0207612|2026-11-02": 30},
        }
        tracker_mod.migrate_state_keys(state, aliases)
        self.assertEqual(list(state["projects"]), ["SO-294254"])
        self.assertEqual(list(state["user_links"]), ["SO-283791"])
        self.assertEqual(state["tick_log"][0]["key"], "SO-283791")
        self.assertEqual(list(state["timesheet_edits"]), ["key:SO-283791|2026-11-02"])


class TaskIdTests(unittest.TestCase):
    BODY = "- [ ] Time estimate \U0001F194 p0207353-time_estimate\n- [ ] Wiring \U0001F194 p0207353-wiring_diagram\n"

    def test_shared_prefix_is_separated_and_kept_one_pinned(self):
        rules = rules_mod.load_rules(RULES)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            made = []
            for project in (japan(), veracyte()):
                path = root / (project.customer + ".md")
                path.write_text("---\nso: [%s]\n---\n%s" % (project.so[0], self.BODY), encoding="utf-8")
                project.note_path = str(path)
                made.append(project)
            lines = tracker_mod.settle_id_prefixes(made, rules, {}, False, root / "backups")
            self.assertEqual((made[0].id_prefix, made[1].id_prefix), ("p0207353", "pso299992"))
            ja = notes.split_frontmatter(Path(made[0].note_path).read_text(encoding="utf-8"))
            ve = notes.split_frontmatter(Path(made[1].note_path).read_text(encoding="utf-8"))
            self.assertEqual(ja[0]["id_prefix"], "p0207353")
            self.assertIn("p0207353-time_estimate", ja[2])
            self.assertIn("pso299992-time_estimate", ve[2])
            self.assertNotIn("p0207353-", ve[2])
            self.assertEqual(len(list((root / "backups").iterdir())), 1)
            self.assertEqual(len(lines), 2)

    def test_new_project_uses_sales_order_prefix(self):
        self.assertEqual(tracker_mod.task_prefix(veracyte()), "pso299992")


class HubTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.vault = self.root / "vault"
        self.japan = self.vault / "Hamilton Japan" / "SO-294254"
        self.veracyte = self.vault / "Veracyte" / "SO-299992"
        for folder, so in ((self.japan, "SO-294254"), (self.veracyte, "SO-299992")):
            folder.mkdir(parents=True)
            (folder / (folder.name + ".md")).write_text(
                "---\nproject_no: '0207353'\nso: [%s]\n---\n" % so, encoding="utf-8"
            )
        self.snapshot_path = self.root / "snapshot.json"
        self.state_path = self.root / "state.json"
        cfg = {
            "vault": str(self.vault), "project_folder_layout": "customer/so",
            "state_path": str(self.state_path), "snapshot_path": str(self.snapshot_path),
            "log_path": str(self.root / "last_run.log"), "backup_root": str(self.root / "backups"),
            "templates_dir": str(self.root / "templates_out"), "rules_path": str(RULES),
            "me": {"name": "Test User"}, "hub": {"port": 8765, "refresh_minutes": 15, "toast": False},
            "tools": {"wire_diagram_builder": ""},
        }
        config_path = self.root / "config.yaml"
        config_path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
        pending = {
            "status": "new", "message_id": "n1", "subject": "Project Assignment - Hamilton Japan | SO-300500 | 0207353 | X | L1",
            "received": "2026-12-01T08:00:00-08:00",
            "parsed": {"customer": "Hamilton Japan", "so": ["SO-300500"], "qte": [], "project_no": "0207353", "level": "L1"},
        }
        self.state_path.write_text(json.dumps({
            "pending": {"n1": pending},
            "key_migration": {"aliases": {"0207353": "SO-294254", "0207612": "SO-283791"}, "shared_old_keys": ["0207353"]},
        }), encoding="utf-8")
        self.snapshot_path.write_text(json.dumps({
            "generated": "2026-12-01T06:30:00-08:00", "today": "2026-12-01", "pending": [], "unmatched": [],
            "projects": [self.project("SO-294254", self.japan, "Hamilton Japan"), self.project("SO-299992", self.veracyte, "Veracyte")],
        }), encoding="utf-8")
        self.runs = []
        self.app = create_app(config_path, port=8765, no_refresh=True, runner=lambda: self.runs.append(1) or 0)
        self.app.testing = True

    def tearDown(self):
        self.tmp.cleanup()

    def project(self, key, folder, customer):
        return {
            "key": key, "name": folder.name, "folder": str(folder), "note_path": str(folder / (folder.name + ".md")),
            "customer": customer, "project_no": "0207353", "so": [key], "qte": [], "level": "", "stage": "Pre-Kickoff",
            "stage_manual": "", "assigned": "", "ship_date": "", "design_need_by": "", "sharepoint": "", "cpr": "", "rmt": "",
            "team": [], "links": [], "triggers": {}, "tasks": [], "emails": [], "so_hints": [], "so_dismissed": [],
        }

    def post(self, url: str, payload: dict):
        headers = dict(HOST, Origin=ORIGIN)
        headers["X-Hub-Token"] = self.app.config["HUB_TOKEN"]
        return self.app.test_client().post(url, json=payload, headers=headers)

    def test_old_shared_key_asks_which_project(self):
        page = self.app.test_client().get("/p/0207353", headers=HOST)
        self.assertEqual(page.status_code, 200)
        html = page.get_data(as_text=True)
        self.assertIn("/p/SO-294254", html)
        self.assertIn("/p/SO-299992", html)

    def test_dashboard_offers_merge_never_merges(self):
        html = self.app.test_client().get("/", headers=HOST).get_data(as_text=True)
        self.assertIn('data-action="merge"', html)
        # every active project with the 020 number is offered; none is chosen for you
        self.assertIn("Merge into Hamilton Japan &middot; SO-294254", html)
        self.assertIn("Merge into Veracyte &middot; SO-299992", html)
        note = (self.japan / "SO-294254.md").read_text(encoding="utf-8")
        self.assertNotIn("SO-300500", note)

    def test_merge_adds_the_order(self):
        response = self.post("/api/pending/merge", {"message_id": "n1", "key": "SO-294254"})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        data, _raw, _body = notes.split_frontmatter((self.japan / "SO-294254.md").read_text(encoding="utf-8"))
        self.assertEqual(data["so"], ["SO-294254", "SO-300500"])
        self.assertEqual(response.get_json()["key"], "SO-294254")
        self.assertEqual(json.loads(self.state_path.read_text(encoding="utf-8"))["pending"]["n1"]["status"], "linked")


if __name__ == "__main__":
    unittest.main()
