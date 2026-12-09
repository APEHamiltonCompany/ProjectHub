import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import yaml

from tracker import team
from tracker.hub.app import create_app

ROOT = Path(__file__).resolve().parents[1]
RULES = ROOT / "tracker" / "rules.yaml"
TODAY = date(2026, 11, 23)


def snapshot(*projects):
    return {"generated": "2026-11-23T10:00:00-08:00", "projects": list(projects)}


def project(key, folder, **extra):
    row = {
        "key": key,
        "name": "Acme " + key,
        "customer": "Acme",
        "so": [key],
        "qte": [],
        "project_no": "",
        "stage": "Design",
        "folder": folder,
        "tasks": [
            {"id": "a", "title": "Late task", "due": "2026-11-01", "mark": " ", "start": "2026-10-20"},
            {"id": "b", "title": "Next task", "due": "2026-12-05", "mark": " "},
            {"id": "c", "title": "Done", "due": "2026-10-01", "mark": "x"},
        ],
    }
    row.update(extra)
    return row


class TeamBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.shared = self.root / "shared"
        self.shared.mkdir()

    def cfg(self, name, email="", **team_conf):
        vault = self.root / ("vault_" + name.split()[0].lower())
        vault.mkdir(exist_ok=True)
        conf = {"publish": True, "shared_dir": str(self.shared)}
        conf.update(team_conf)
        return {"vault": str(vault), "me": {"name": name, "email": email}, "team": conf}

    def set_role(self, name, role):
        rows = team.read_roster(self.cfg(name))
        for row in rows:
            if row["name"] == name:
                row["role"] = role
        (self.shared / team.ROSTER_NAME).write_text(team.roster_text(rows), encoding="utf-8")


class PublishTests(TeamBase):
    def test_first_publish_joins_roster_and_writes_status(self):
        cfg = self.cfg("Cristian Uribe", "c@x.com")
        result = team.publish(cfg, snapshot(project("SO-1", "f1"), project("SO-2", "f2")), {"SO-2": {}}, TODAY)
        self.assertTrue(result["ok"])
        roster = team.read_roster(cfg)
        self.assertEqual([r["name"] for r in roster], ["Cristian Uribe"])
        status = json.loads((self.shared / "Cristian Uribe" / "status.json").read_text(encoding="utf-8"))
        self.assertEqual([p["key"] for p in status["projects"]], ["SO-1"])
        row = status["projects"][0]
        self.assertEqual(row["overdue"], [{"title": "Late task", "due": "2026-11-01"}])
        self.assertEqual(row["next_due"]["title"], "Late task")
        self.assertEqual((row["tasks_done"], row["tasks_total"]), (1, 3))
        self.assertEqual((row["start"], row["finish"], row["dates_from"]), ("2026-10-20", "2026-12-05", "tasks"))
        js = (self.shared / "Cristian Uribe" / "status.js").read_text(encoding="utf-8")
        self.assertIn('window.TEAM_STATUS["Cristian Uribe"]', js)
        self.assertTrue((self.shared / "Team Status.html").is_file())
        self.assertTrue((self.shared / "team_view.js").is_file())

    def test_roster_appends_new_hire_and_keeps_roles(self):
        team.publish(self.cfg("Cristian Uribe"), snapshot(), {}, TODAY)
        self.set_role("Cristian Uribe", "manager")
        team.publish(self.cfg("New Hire"), snapshot(), {}, TODAY)
        team.publish(self.cfg("Cristian Uribe"), snapshot(), {}, TODAY)
        rows = team.read_roster(self.cfg("x"))
        self.assertEqual([(r["name"], r["role"]) for r in rows], [("Cristian Uribe", "manager"), ("New Hire", "")])

    def test_schedule_window_and_pm_win(self):
        row = project("SO-1", "f1", schedule={"pm": "CD (L1R)", "start": "2026-06-16", "finish": "2026-09-23", "level": "L1R"})
        status = team.build_status(self.cfg("A B"), snapshot(row), {}, TODAY)
        out = status["projects"][0]
        self.assertEqual((out["pm"], out["start"], out["finish"], out["dates_from"]), ("Chris Derby", "2026-06-16", "2026-09-23", "schedule"))
        self.assertEqual(out["phases"], [])
        phase = {"name": "Testing", "start": "2026-08-01", "finish": "2026-08-10", "pct": 50, "people": ["A B"]}
        row["schedule"]["phases"] = [phase]
        out = team.build_status(self.cfg("A B"), snapshot(row), {}, TODAY)["projects"][0]
        self.assertEqual(out["phases"], [phase])

    def test_schedule_phases_reach_the_snapshot(self):
        from tracker import tracker as tracker_mod
        sp = {"pm": "CD", "start": "2026-06-16", "finish": "2026-09-23", "people": [{"name": "A B"}], "rows": [
            {"name": "SO-1 - Testing", "start": "2026-08-01", "finish": "2026-08-10", "pct": "50", "people": [{"name": "A B", "email": ""}]},
            {"name": "Notes", "start": "", "finish": "", "pct": 0, "people": []},
        ]}
        snap = snapshot(project("SO-1", "f1"))
        tracker_mod.add_team_fields(self.cfg("A B"), snap, {"SO-1": sp})
        phases = snap["projects"][0]["schedule"]["phases"]
        self.assertEqual(len(phases), 1)
        self.assertEqual((phases[0]["start"], phases[0]["finish"], phases[0]["pct"], phases[0]["people"]), ("2026-08-01", "2026-08-10", 50, ["A B"]))

    def test_known_pms_written_once_and_hand_edits_kept(self):
        cfg = self.cfg("Cristian Uribe")
        team.publish(cfg, snapshot(), {}, TODAY)
        self.assertEqual(team.file_pms(team.read_team_file(cfg)), team.KNOWN_PMS)
        rows = team.read_roster(cfg)
        pms = dict(team.KNOWN_PMS, CD="Chris D.", ZZ="New PM")
        (self.shared / team.ROSTER_NAME).write_text(team.roster_text(rows, pms), encoding="utf-8")
        team.publish(self.cfg("New Hire"), snapshot(), {}, TODAY)
        self.assertEqual(team.file_pms(team.read_team_file(cfg)), pms)
        self.assertEqual([r["name"] for r in team.read_roster(cfg)], ["Cristian Uribe", "New Hire"])
        self.assertEqual(team.pm_name("ZZ", team.read_pms(cfg)), "New PM")
        self.assertEqual(team.pm_name("XY (L2)", team.read_pms(cfg)), "XY")

    def test_nothing_published_offline_or_unreachable_or_off(self):
        cfg = dict(self.cfg("A B"), offline={"active": True})
        self.assertFalse(team.publish(cfg, snapshot(), {}, TODAY)["ok"])
        cfg = self.cfg("A B", shared_dir=str(self.root / "missing"))
        self.assertFalse(team.publish(cfg, snapshot(), {}, TODAY)["ok"])
        cfg = self.cfg("A B", publish=False)
        self.assertFalse(team.publish(cfg, snapshot(), {}, TODAY)["ok"])
        self.assertFalse((self.shared / team.ROSTER_NAME).exists())


class ReassignTests(TeamBase):
    def setUp(self):
        super().setUp()
        self.old = self.cfg("Old Owner")
        self.new = self.cfg("New Owner")
        self.boss = self.cfg("Team Manager")
        self.folder = Path(self.old["vault"]) / "Acme" / "SO-1"
        self.folder.mkdir(parents=True)
        (self.folder / "SO-1.md").write_text("note", encoding="utf-8")
        for cfg in (self.old, self.new, self.boss):
            team.publish(cfg, snapshot(), {}, TODAY)
        self.row = project("SO-1", str(self.folder))

    def test_anyone_on_the_roster_can_reassign(self):
        team.write_request(self.new, self.row, "Old Owner", "New Owner")
        team.write_request(self.boss, self.row, "Old Owner", "New Owner")
        with self.assertRaises(PermissionError):
            team.write_request(self.cfg("Outsider"), self.row, "Old Owner", "New Owner")
        self.assertEqual(len(team.my_transfers(self.new)["incoming"]), 2)

    def test_forged_request_is_ignored(self):
        (self.shared / team.REQUESTS_DIR).mkdir()
        forged = {"id": "x1", "key": "SO-1", "from": "Old Owner", "to": "New Owner", "by": "Outsider"}
        (self.shared / team.REQUESTS_DIR / "x1.json").write_text(json.dumps(forged), encoding="utf-8")
        self.assertEqual(team.my_transfers(self.new)["incoming"], [])

    def test_flow_flags_both_owners_and_imports_without_overwrite(self):
        self.set_role("Team Manager", "manager")
        request = team.write_request(self.boss, self.row, "Old Owner", "New Owner")
        incoming = team.my_transfers(self.new)["incoming"]
        outgoing = team.my_transfers(self.old)["outgoing"]
        self.assertEqual([r["id"] for r in incoming], [request["id"]])
        self.assertEqual([r["id"] for r in outgoing], [request["id"]])
        self.assertEqual(outgoing[0]["state"], "pending")
        result = team.import_transfer(self.new, incoming[0])
        target = Path(result["folder"])
        self.assertEqual((target / "SO-1.md").read_text(encoding="utf-8"), "note")
        self.assertTrue(self.folder.is_dir())
        self.assertEqual(team.my_transfers(self.old)["outgoing"][0]["state"], "imported")
        self.assertTrue(team.my_transfers(self.new)["incoming"][0]["replied"])
        with self.assertRaises(FileExistsError):
            team.import_transfer(self.new, incoming[0])
        published = snapshot(project("SO-1", str(self.folder)))
        team.publish(self.old, published, {}, TODAY)
        status = json.loads((self.shared / "Old Owner" / "status.json").read_text(encoding="utf-8"))
        self.assertEqual(status["projects"][0]["reassigned_to"], "New Owner")

    def test_old_owner_moves_folder_after_verified_import(self):
        self.set_role("Team Manager", "manager")
        (self.folder / "data.xlsx").write_bytes(b"12345")
        team.write_request(self.boss, self.row, "Old Owner", "New Owner")
        reassigned = {}
        self.assertEqual(team.finish_outgoing(self.old, reassigned), [])
        self.assertTrue(self.folder.is_dir())
        incoming = team.my_transfers(self.new)["incoming"][0]
        target = Path(team.import_transfer(self.new, incoming)["folder"])
        (target / "data.xlsx").write_bytes(b"123")
        lines = team.finish_outgoing(self.old, reassigned)
        self.assertIn("differs", lines[0])
        self.assertTrue(self.folder.is_dir())
        self.assertEqual(reassigned, {})
        (target / "data.xlsx").write_bytes(b"12345")
        (target / "extra.txt").write_text("new owner's file", encoding="utf-8")
        lines = team.finish_outgoing(self.old, reassigned)
        moved = Path(self.old["vault"]) / "_Reassigned" / "Acme" / "SO-1"
        self.assertTrue(moved.is_dir(), lines)
        self.assertFalse(self.folder.exists())
        self.assertFalse(self.folder.parent.exists())
        entry = reassigned["SO-1"]
        self.assertEqual((entry["to"], entry["folder"], entry["old_copy"]), ("New Owner", str(target), str(moved)))
        self.assertEqual(entry["note"], str(target / "SO-1.md"))
        self.assertEqual(entry["numbers"], ["SO-1"])
        self.assertEqual(team.reassigned_numbers(reassigned), {"SO-1"})
        self.assertEqual(team.finish_outgoing(self.old, reassigned), [])
        self.assertTrue(team.my_transfers(self.old)["outgoing"][0]["replied"])

    def test_same_project_reassigned_twice_is_cleaned_once(self):
        self.set_role("Team Manager", "manager")
        team.write_request(self.boss, self.row, "Old Owner", "New Owner")
        team.write_request(self.boss, self.row, "Old Owner", "New Owner")
        first, second = team.my_transfers(self.new)["incoming"]
        target = Path(team.import_transfer(self.new, first)["folder"])
        target.rename(target.with_name("SO-1 first"))
        team.import_transfer(self.new, second)
        reassigned = {}
        self.assertEqual(len(team.finish_outgoing(self.old, reassigned)), 2)
        self.assertEqual(team.finish_outgoing(self.old, reassigned), [])
        self.assertEqual(team.finish_outgoing(self.old, reassigned), [])

    def test_cleanup_ignores_rewritten_note_but_requires_one(self):
        self.set_role("Team Manager", "manager")
        (self.folder / "Docs").mkdir()
        (self.folder / "Docs" / "spec.md").write_text("spec", encoding="utf-8")
        team.write_request(self.boss, self.row, "Old Owner", "New Owner")
        target = Path(team.import_transfer(self.new, team.my_transfers(self.new)["incoming"][0])["folder"])
        (target / "SO-1.md").unlink()
        reassigned = {}
        self.assertIn("no project note", team.finish_outgoing(self.old, reassigned)[0])
        self.assertTrue(self.folder.is_dir())
        (target / "SO-1.md").write_text("note rewritten by the new owner's hub, much longer", encoding="utf-8")
        (target / "Docs" / "spec.md").write_text("changed spec", encoding="utf-8")
        self.assertIn("differs", team.finish_outgoing(self.old, reassigned)[0])
        (target / "Docs" / "spec.md").write_text("spec", encoding="utf-8")
        lines = team.finish_outgoing(self.old, reassigned)
        self.assertFalse(self.folder.exists(), lines)
        self.assertEqual(reassigned["SO-1"]["to"], "New Owner")

    def test_cleanup_never_moves_folders_outside_my_vault(self):
        self.set_role("Team Manager", "manager")
        outside = self.root / "elsewhere" / "SO-1"
        outside.mkdir(parents=True)
        team.write_request(self.boss, project("SO-1", str(outside)), "Old Owner", "New Owner")
        team.import_transfer(self.new, team.my_transfers(self.new)["incoming"][0])
        reassigned = {}
        lines = team.finish_outgoing(self.old, reassigned)
        self.assertIn("not in my vault", lines[0])
        self.assertTrue(outside.is_dir())
        self.assertEqual(reassigned, {})

    def test_decline_closes_transfer_for_old_owner(self):
        self.set_role("Team Manager", "manager")
        team.write_request(self.boss, self.row, "Old Owner", "New Owner")
        incoming = team.my_transfers(self.new)["incoming"][0]
        team.write_reply(self.new, incoming, "declined")
        outgoing = team.my_transfers(self.old)["outgoing"][0]
        self.assertEqual(outgoing["state"], "declined")
        self.assertFalse(outgoing["replied"])
        team.publish(self.old, snapshot(project("SO-1", str(self.folder))), {}, TODAY)
        status = json.loads((self.shared / "Old Owner" / "status.json").read_text(encoding="utf-8"))
        self.assertEqual(status["projects"][0]["reassigned_to"], "")
        with self.assertRaises(ValueError):
            team.merge_transfer(self.new, incoming | {"state": "declined"}, str(self.folder))

    def test_cancel_by_anyone_on_the_roster(self):
        team.write_request(self.boss, self.row, "Old Owner", "New Owner")
        request = team.list_requests(self.new)[0]
        with self.assertRaises(PermissionError):
            team.cancel_transfer(self.cfg("Outsider"), request)
        team.cancel_transfer(self.new, request)
        self.assertEqual(team.list_requests(self.boss)[0]["state"], "cancelled")
        self.assertTrue(team.my_transfers(self.new)["incoming"][0]["replied"])
        self.assertTrue(team.my_transfers(self.old)["outgoing"][0]["replied"])
        with self.assertRaises(ValueError):
            team.cancel_transfer(self.boss, team.list_requests(self.boss)[0])

    def test_merge_keeps_both_skips_identical_and_lets_old_owner_clean_up(self):
        self.set_role("Team Manager", "manager")
        (self.folder / "data.xlsx").write_bytes(b"12345")
        (self.folder / "same.txt").write_text("same", encoding="utf-8")
        (self.folder / "Docs").mkdir()
        (self.folder / "Docs" / "plan.docx").write_bytes(b"old plan")
        mine = Path(self.new["vault"]) / "Acme SO-1"
        (mine / "Docs").mkdir(parents=True)
        (mine / "Acme SO-1.md").write_text("my note", encoding="utf-8")
        (mine / "data.xlsx").write_bytes(b"other")
        (mine / "data (2).xlsx").write_bytes(b"taken")
        (mine / "same.txt").write_text("same", encoding="utf-8")
        (mine / "Docs" / "plan.docx").write_bytes(b"my plan")
        team.write_request(self.boss, self.row, "Old Owner", "New Owner")
        incoming = team.my_transfers(self.new)["incoming"][0]
        candidates = team.merge_candidates(self.new, incoming, [
            {"name": "Other", "folder": str(Path(self.new["vault"])), "so": ["SO-1"]},
            {"name": "Acme SO-1", "folder": str(mine), "so": ["SO-1"]},
        ])
        self.assertEqual([(c["rel"], c["match"]) for c in candidates], [("Acme SO-1", True)])
        with self.assertRaises(ValueError):
            team.merge_transfer(self.new, incoming, str(self.folder))
        result = team.merge_transfer(self.new, incoming, str(mine))
        self.assertEqual((result["renamed"], result["skipped"]), (2, 1))
        self.assertEqual((mine / "data.xlsx").read_bytes(), b"other")
        self.assertEqual((mine / "data (3).xlsx").read_bytes(), b"12345")
        self.assertEqual((mine / "Docs" / "plan (2).docx").read_bytes(), b"old plan")
        self.assertEqual((mine / "Previous owner notes" / "SO-1.md").read_text(encoding="utf-8"), "note")
        self.assertEqual((mine / "Acme SO-1.md").read_text(encoding="utf-8"), "my note")
        self.assertFalse((mine / "same (2).txt").exists())
        outgoing = team.my_transfers(self.old)["outgoing"][0]
        self.assertEqual((outgoing["state"], outgoing["merged"]), ("imported", True))
        reassigned = {}
        lines = team.finish_outgoing(self.old, reassigned)
        self.assertFalse(self.folder.exists(), lines)
        self.assertEqual(reassigned["SO-1"]["folder"], str(mine))

    def test_merge_cleanup_waits_when_a_file_is_missing(self):
        self.set_role("Team Manager", "manager")
        (self.folder / "data.xlsx").write_bytes(b"12345")
        mine = Path(self.new["vault"]) / "Acme SO-1"
        mine.mkdir()
        (mine / "Acme SO-1.md").write_text("my note", encoding="utf-8")
        team.write_request(self.boss, self.row, "Old Owner", "New Owner")
        team.merge_transfer(self.new, team.my_transfers(self.new)["incoming"][0], str(mine))
        (mine / "data.xlsx").unlink()
        lines = team.finish_outgoing(self.old, {})
        self.assertIn("data.xlsx", lines[0])
        self.assertTrue(self.folder.is_dir())

    def test_reassign_blocked_when_r_is_down(self):
        self.set_role("Team Manager", "manager")
        with self.assertRaises(OSError):
            team.write_request(dict(self.boss, offline={"active": True}), self.row, "Old Owner", "New Owner")


class FlagTests(TeamBase):
    def test_owner_flags(self):
        cfg = self.cfg("Cristian Uribe")
        row = {"sheet": {"ae_name": "Travis Davidson"}}
        flags = team.owner_flags(cfg, row, [{"name": "Travis Davidson"}], False)
        self.assertEqual(len(flags), 2)
        self.assertIn("Travis Davidson", flags[0])
        self.assertEqual(team.owner_flags(cfg, {"sheet": {"ae_name": "Cristian Uribe"}}, [], True), [])
        self.assertEqual(team.owner_flags(cfg, {"sheet": {"ae_name": "JI"}}, [], None), [])


class HubTeamTests(TeamBase):
    def make_app(self, cfg):
        cfg = dict(cfg)
        cfg.update(
            state_path=str(self.root / "state.json"),
            snapshot_path=str(self.root / "snapshot.json"),
            rules_path=str(RULES),
            ape_sheet={"enabled": False},
        )
        path = self.root / "config.yaml"
        path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
        (self.root / "snapshot.json").write_text(json.dumps(snapshot()), encoding="utf-8")
        app = create_app(path, port=8765, no_refresh=True, runner=lambda: 0)
        app.config["TESTING"] = True
        return app

    def test_team_page_and_reassign_for_everyone_on_the_roster(self):
        team.publish(self.cfg("Old Owner"), snapshot(project("SO-1", "f")), {}, TODAY)
        app = self.make_app(self.cfg("New Owner"))
        client = app.test_client()
        client.environ_base["HTTP_HOST"] = "127.0.0.1:8765"
        client.get = lambda url, _get=client.get: _get(url, base_url="http://127.0.0.1:8765")
        self.assertEqual(client.get("/team").status_code, 404)
        team.publish(self.cfg("New Owner"), snapshot(), {}, TODAY)
        page = client.get("/team")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"TeamView.render", page.data)
        self.assertIn(b"team-reassign-box", page.data)
        self.assertEqual(client.get("/team/view.js").status_code, 200)

    def test_reassigned_section_and_read_only_page(self):
        note = self.root / "new_note.md"
        note.write_text("# Live note from the new owner", encoding="utf-8")
        (self.root / "state.json").write_text(json.dumps({"reassigned_projects": {"SO-1": {
            "id": "r1", "name": "Acme SO-1", "customer": "Acme", "to": "New Owner", "folder": str(self.root),
            "note": str(note), "old_copy": str(self.root), "numbers": ["SO-1"], "at": "2026-11-30T10:00:00-08:00",
        }}}), encoding="utf-8")
        app = self.make_app(self.cfg("Old Owner", publish=False))
        client = app.test_client()
        base = "http://127.0.0.1:8765"
        listing = client.get("/projects", base_url=base).get_data(as_text=True)
        self.assertIn('data-fold="reassigned"', listing)
        self.assertIn('href="/reassigned/SO-1"', listing)
        self.assertIn('data-where="reassigned" data-name="SO-1" data-what="old"', listing)
        page = client.get("/reassigned/SO-1", base_url=base).get_data(as_text=True)
        self.assertIn("Live note from the new owner", page)
        self.assertIn("read-only", page)
        self.assertEqual(client.get("/reassigned/nope", base_url=base).status_code, 404)

    def test_manager_mode_is_view_only(self):
        team.publish(self.cfg("Old Owner"), snapshot(project("SO-1", "f")), {}, TODAY)
        app = self.make_app(self.cfg("Viewer", manager_mode=True))
        client = app.test_client()
        client.environ_base["HTTP_HOST"] = "127.0.0.1:8765"
        client.get = lambda url, _get=client.get: _get(url, base_url="http://127.0.0.1:8765")
        page = client.get("/team")
        self.assertEqual(page.status_code, 200)
        self.assertNotIn(b"team-reassign-box", page.data)
        self.assertNotIn(b'data-action="team-reassign"', page.data)

    def test_reassign_from_project_page(self):
        team.publish(self.cfg("New Owner"), snapshot(), {}, TODAY)
        team.publish(self.cfg("Old Owner"), snapshot(), {}, TODAY)
        folder = self.root / "vault_old" / "Acme SO-1"
        folder.mkdir(parents=True)
        app = self.make_app(self.cfg("Old Owner"))
        (self.root / "snapshot.json").write_text(json.dumps(snapshot(project("SO-1", str(folder)))), encoding="utf-8")
        base = "http://127.0.0.1:8765"
        client = app.test_client()
        page = client.get("/p/SO-1", base_url=base).get_data(as_text=True)
        self.assertIn('data-action="project-reassign"', page)
        self.assertIn('<option value="New Owner">', page)
        self.assertNotIn('<option value="Old Owner">', page)
        self.assertIn('href="/team"', page)
        headers = {"X-Hub-Token": app.config["HUB_TOKEN"], "Origin": base}
        post = lambda body: client.post("/api/project/reassign", json=body, headers=headers, base_url=base)
        self.assertEqual(post({"key": "SO-1", "to": "Nobody"}).status_code, 400)
        response = post({"key": "SO-1", "to": "New Owner"})
        self.assertEqual(response.status_code, 200, response.get_json())
        request_ = team.list_requests(self.cfg("New Owner"))[0]
        self.assertEqual((request_["from"], request_["to"], request_["from_folder"]), ("Old Owner", "New Owner", str(folder)))
        self.assertEqual(post({"key": "SO-1", "to": "New Owner"}).status_code, 409)
        page = client.get("/p/SO-1", base_url=base).get_data(as_text=True)
        self.assertIn("Reassign to New Owner pending", page)
        self.assertNotIn('data-action="project-reassign"', page)


if __name__ == "__main__":
    unittest.main()
