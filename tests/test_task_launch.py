from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tracker import notes
from tracker.hub.app import create_app
from tests.test_hub import HOST, ORIGIN
from tests.test_project_files import (
    DESCRIPTION_PARAGRAPH,
    PART_PARAGRAPH,
    document_xml,
    example_project_files,
    make_docx,
)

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

<!-- tracker:start (auto-managed; tick boxes freely) -->
**Pre-Fabrication**
- [ ] Review CPR/SO \U0001F4C5 2026-11-02 \0001F194 P0207000-REVIEW_CPR_SO
- [ ] Time estimate \U0001F4C5 2026-11-02 \U0001F194 time_estimate
<!-- tracker:end -->
"""


class TaskLaunchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.vault = self.root / "vault"
        self.vault.mkdir()
        self.folder = self.vault / "Acme SO-1 0207000"
        self.folder.mkdir()
        self.note = self.folder / "Acme SO-1 0207000.md"
        self.note.write_text(NOTE_TEXT, encoding="utf-8")
        self.exe = self.root / "WireDiagramBuilder.exe"
        self.exe.write_bytes(b"MZ")
        self.other = self.root / "Other Tool.exe"
        self.other.write_bytes(b"MZ")
        self.missing = self.root / "Missing.exe"
        self.rules_path = self.root / "rules.yaml"
        self.rules_path.write_text(
            yaml.safe_dump(
                {
                    "stages": ["Pre-Fabrication", "System Test", "Closeout", "Completion"],
                    "workflow": [
                        {
                            "id": "p0207000-review_cpr_so",
                            "stage": "Pre-Fabrication",
                            "title": "Review CPR/SO",
                            "launch": str(self.exe),
                        },
                        {
                            "id": "time_estimate",
                            "stage": "Pre-Fabrication",
                            "title": "Time estimate",
                            "launch": str(self.missing),
                        },
                        {"id": "wiring_diagram", "stage": "Pre-Fabrication", "title": "Wiring diagram"},
                    ],
                }
            ),
            encoding="utf-8",
        )
        self.state_path = self.root / "state.json"
        self.snapshot_path = self.root / "snapshot.json"
        self.config_path = self.root / "config.yaml"
        self.cfg = {
            "vault": str(self.vault),
            "exclude_folders": ["General"],
            "state_path": str(self.state_path),
            "snapshot_path": str(self.snapshot_path),
            "log_path": str(self.root / "last_run.log"),
            "backup_root": str(self.root / "backups"),
            "templates_dir": str(self.root / "templates"),
            "rules_path": str(self.rules_path),
            "me": {"name": "Anthony Zunino"},
            "hub": {"port": 8765, "refresh_minutes": 15, "toast": False},
        }
        self.config_path.write_text(yaml.safe_dump(self.cfg), encoding="utf-8")
        self.state_path.write_text(
            json.dumps({"pending": {}, "unmatched": [], "email_overrides": {}, "due_overrides": {}}),
            encoding="utf-8",
        )
        self.snapshot_path.write_text(json.dumps(self.snapshot()), encoding="utf-8")
        self.launched = []
        self.app = create_app(self.config_path, port=8765, no_refresh=True, runner=lambda: 0)
        self.app.testing = True
        self.app.config["LAUNCHER"] = self.launched.append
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
                    "links": [],
                    "triggers": {},
                    "tasks": [
                        {
                            "id": "p0207000-review_cpr_so",
                            "title": "Review CPR/SO",
                            "stage": "Pre-Fabrication",
                            "due": "2026-11-02",
                            "status": "open",
                            "mark": " ",
                            "source": "tracker",
                        },
                        {
                            "id": "time_estimate",
                            "title": "Time estimate",
                            "stage": "Pre-Fabrication",
                            "due": "2026-11-02",
                            "status": "open",
                            "mark": " ",
                            "source": "tracker",
                        },
                    ],
                    "emails": [],
                }
            ],
            "pending": [],
            "unmatched": [],
        }

    def post(self, url: str, payload: dict, token: str | None = None):
        headers = dict(HOST)
        headers["X-Hub-Token"] = self.token if token is None else token
        headers["Origin"] = ORIGIN
        return self.client.post(url, json=payload, headers=headers)

    def page(self) -> str:
        return self.client.get("/p/0207000", headers=HOST).get_data(as_text=True)

    def frontmatter(self) -> tuple[dict, str]:
        text, _nl, _bom, _enc = notes.read_text(self.note)
        data, _raw, body = notes.split_frontmatter(text)
        return data, body

    def test_template_default_renders_launch_button(self):
        page = self.page()
        self.assertIn('data-action="task-launch"', page)
        self.assertIn('data-task-id="p0207000-review_cpr_so"', page)
        self.assertIn("WireDiagramBuilder", page)
        self.assertIn(str(self.exe), page)

    def test_launch_uses_template_target(self):
        response = self.post("/api/task/launch", {"key": "0207000", "task_id": "p0207000-review_cpr_so"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["launched"], str(self.exe))
        self.assertEqual(self.launched, [str(self.exe)])

    def test_launch_unknown_task_404(self):
        response = self.post("/api/task/launch", {"key": "0207000", "task_id": "nope"})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.get_json()["error"], "no shortcut for this task")
        self.assertEqual(self.launched, [])

    def test_launch_missing_file_404(self):
        response = self.post("/api/task/launch", {"key": "0207000", "task_id": "time_estimate"})
        self.assertEqual(response.status_code, 404)
        self.assertIn("not found", response.get_json()["error"])
        self.assertEqual(self.launched, [])

    def test_launch_set_writes_frontmatter_and_keeps_body(self):
        before, body_before = self.frontmatter()
        response = self.post(
            "/api/task/launch_set",
            {"key": "0207000", "task_id": "p0207000-review_cpr_so", "target": str(self.other)},
        )
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["launch"], str(self.other))
        self.assertEqual(payload["source"], "project")
        after, body_after = self.frontmatter()
        self.assertEqual(body_after, body_before)
        self.assertEqual(after["task_launch"], {"p0207000-review_cpr_so": str(self.other)})
        for key in ("project_no", "customer", "team", "ship_date"):
            self.assertEqual(after[key], before[key])
        launched = self.post("/api/task/launch", {"key": "0207000", "task_id": "p0207000-review_cpr_so"})
        self.assertEqual(launched.status_code, 200)
        self.assertEqual(self.launched, [str(self.other)])

    def test_launch_none_suppresses_and_reset_restores(self):
        suppressed = self.post(
            "/api/task/launch_set", {"key": "0207000", "task_id": "p0207000-review_cpr_so", "target": ""}
        )
        self.assertEqual(suppressed.status_code, 200)
        self.assertEqual(suppressed.get_json()["launch"], "")
        self.assertEqual(suppressed.get_json()["source"], "project")
        self.assertNotIn(
            'data-action="task-launch" data-key="0207000" data-task-id="p0207000-review_cpr_so"', self.page()
        )
        self.assertEqual(
            self.post("/api/task/launch", {"key": "0207000", "task_id": "p0207000-review_cpr_so"}).status_code, 404
        )
        reset = self.post("/api/task/launch_set", {"key": "0207000", "task_id": "p0207000-review_cpr_so", "reset": True})
        self.assertEqual(reset.status_code, 200)
        self.assertEqual(reset.get_json()["launch"], str(self.exe))
        self.assertEqual(reset.get_json()["source"], "template")
        data, _body = self.frontmatter()
        self.assertNotIn("task_launch", data)
        self.assertIn(
            'data-action="task-launch" data-key="0207000" data-task-id="p0207000-review_cpr_so"', self.page()
        )

    def test_launch_set_rejects_missing_path_and_strips_quotes(self):
        bad = self.post(
            "/api/task/launch_set",
            {"key": "0207000", "task_id": "p0207000-review_cpr_so", "target": str(self.root / "nope.exe")},
        )
        self.assertEqual(bad.status_code, 400)
        self.assertIn("existing file/folder", bad.get_json()["error"])
        quoted = self.post(
            "/api/task/launch_set",
            {"key": "0207000", "task_id": "p0207000-review_cpr_so", "target": '"%s"' % self.other},
        )
        self.assertEqual(quoted.status_code, 200)
        self.assertEqual(quoted.get_json()["launch"], str(self.other))
        data, _body = self.frontmatter()
        self.assertEqual(data["task_launch"]["p0207000-review_cpr_so"], str(self.other))

    def test_launch_set_requires_known_project(self):
        self.assertEqual(
            self.post("/api/task/launch_set", {"key": "nope", "task_id": "p0207000-review_cpr_so", "target": ""}).status_code,
            404,
        )
        self.assertEqual(
            self.post("/api/task/launch_set", {"key": "0207000", "task_id": "", "target": ""}).status_code, 400
        )

    def tool_app(self, tools: dict, workflow: list | None = None):
        rules_path = self.root / "rules_tool.yaml"
        rules_path.write_text(
            yaml.safe_dump(
                {
                    "stages": ["Pre-Fabrication", "System Test", "Closeout", "Completion"],
                    "workflow": workflow
                    or [
                        {
                            "id": "p0207000-review_cpr_so",
                            "stage": "Pre-Fabrication",
                            "title": "Review CPR/SO",
                            "launch": "tool:wire_diagram_builder",
                        },
                        {"id": "time_estimate", "stage": "Pre-Fabrication", "title": "Time estimate"},
                    ],
                }
            ),
            encoding="utf-8",
        )
        cfg = dict(self.cfg)
        cfg["rules_path"] = str(rules_path)
        cfg["tools"] = tools
        self.config_path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
        app = create_app(self.config_path, port=8765, no_refresh=True, runner=lambda: 0)
        app.testing = True
        app.config["LAUNCHER"] = self.launched.append
        return app

    def tool_post(self, app, url: str, payload: dict):
        headers = dict(HOST)
        headers["X-Hub-Token"] = app.config["HUB_TOKEN"]
        headers["Origin"] = ORIGIN
        return app.test_client().post(url, json=payload, headers=headers)

    def test_tool_launch_resolves_from_config(self):
        app = self.tool_app({"wire_diagram_builder": str(self.exe)})
        page = app.test_client().get("/p/0207000", headers=HOST).get_data(as_text=True)
        self.assertIn("WireDiagramBuilder", page)
        self.assertIn(str(self.exe), page)
        response = self.tool_post(app, "/api/task/launch", {"key": "0207000", "task_id": "p0207000-review_cpr_so"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["launched"], str(self.exe))
        self.assertEqual(self.launched, [[str(self.exe), "--project-folder", str(self.folder)]])
        written = json.loads((self.folder / ".projectdata" / "project.json").read_text(encoding="utf-8"))
        self.assertEqual(written["written_by"], "ProjectHub")

    def test_wire_diagram_builder_explicit_args_override_default(self):
        app = self.tool_app({"wire_diagram_builder": {"path": str(self.exe), "args": []}})
        response = self.tool_post(app, "/api/task/launch", {"key": "0207000", "task_id": "p0207000-review_cpr_so"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.launched, [str(self.exe)])

    def test_unset_tool_has_no_launch_button(self):
        app = self.tool_app({"wire_diagram_builder": ""})
        page = app.test_client().get("/p/0207000", headers=HOST).get_data(as_text=True)
        self.assertNotIn(
            'data-action="task-launch" data-key="0207000" data-task-id="p0207000-review_cpr_so"', page
        )
        response = self.tool_post(app, "/api/task/launch", {"key": "0207000", "task_id": "p0207000-review_cpr_so"})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.launched, [])

    def parts_tools(self) -> dict:
        return {
            "parts_list_helper": {
                "path": str(self.exe),
                "args": ["--project-folder", "{project_folder}"],
                "project_context": True,
            }
        }

    def parts_workflow(self, launch_args=None, email_action=None) -> list:
        step = {
            "id": "review_cpr_so",
            "stage": "Pre-Fabrication",
            "title": "Part Requirements for Testing",
            "launch": "tool:parts_list_helper",
        }
        if launch_args is not None:
            step["launch_args"] = launch_args
        if email_action is not None:
            step["email_action"] = email_action
        return [step, {"id": "time_estimate", "stage": "Pre-Fabrication", "title": "Time estimate"}]

    def email_action(self) -> dict:
        return {
            "tool": "parts_list_helper",
            "args": ["--compose-email", "testing"],
            "requires": ".projectdata/parts_request.json",
            "label": "E-mail",
        }

    def test_dict_tool_with_step_launch_args(self):
        app = self.tool_app(self.parts_tools(), self.parts_workflow(["--mode", "testing"]))
        response = self.tool_post(app, "/api/task/launch", {"key": "0207000", "task_id": "p0207000-review_cpr_so"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["launched"], str(self.exe))
        self.assertEqual(
            self.launched,
            [[str(self.exe), "--project-folder", str(self.folder), "--mode", "testing"]],
        )

    def test_string_tool_launch_stays_a_string(self):
        app = self.tool_app({"other_tool": str(self.exe)}, [
            {"id": "p0207000-review_cpr_so", "stage": "Pre-Fabrication", "title": "Review CPR/SO",
             "launch": "tool:other_tool"},
            {"id": "time_estimate", "stage": "Pre-Fabrication", "title": "Time estimate"},
        ])
        response = self.tool_post(app, "/api/task/launch", {"key": "0207000", "task_id": "p0207000-review_cpr_so"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.launched, [str(self.exe)])

    def test_missing_placeholder_returns_400(self):
        tools = {"parts_list_helper": {"path": str(self.exe), "args": ["--so", "{so}"]}}
        app = self.tool_app(tools, self.parts_workflow())
        response = self.tool_post(app, "/api/task/launch", {"key": "0207000", "task_id": "p0207000-review_cpr_so"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "this project has no so")
        self.assertEqual(self.launched, [])

    def test_project_json_written_before_launch(self):
        data = self.snapshot()
        data["projects"][0].update(
            {
                "sheet": {
                    "ae_name": "A E",
                    "me_name": "M E",
                    "pm_name": "P M",
                    "support_name": "S S",
                    "sales_manager": "Sales",
                    "instrument": "Vantage",
                    "description": "Acme assay",
                    "sk": "SK-1",
                    "level": "L1",
                },
                "triggers": {"work_order_firm": "2026-11-05"},
                "design_review": "https://example.com/dr",
            }
        )
        self.snapshot_path.write_text(json.dumps(data), encoding="utf-8")
        app = self.tool_app(self.parts_tools(), self.parts_workflow(["--mode", "testing"]))
        response = self.tool_post(app, "/api/task/launch", {"key": "0207000", "task_id": "p0207000-review_cpr_so"})
        self.assertEqual(response.status_code, 200)
        written = json.loads((self.folder / ".projectdata" / "project.json").read_text(encoding="utf-8"))
        self.assertEqual(written["written_by"], "ProjectHub")
        self.assertEqual(written["ape_sheet"]["ae"], "A E")
        self.assertEqual(written["ape_sheet"]["sk"], "SK-1")
        self.assertEqual(written["links"]["sharepoint"], "https://example.com/sp")
        self.assertEqual(written["links"]["design_review"], "https://example.com/dr")
        self.assertEqual(written["dates"]["work_order_firm"], "2026-11-05")
        self.assertEqual(written["dates"]["ship_date"], "2026-12-01")
        self.assertEqual(written["upper_level"], "SK-1")
        self.assertEqual(len(self.launched), 1)

    def test_email_action_hidden_without_parts_request(self):
        app = self.tool_app(self.parts_tools(), self.parts_workflow(["--mode", "testing"], self.email_action()))
        page = app.test_client().get("/p/0207000", headers=HOST).get_data(as_text=True)
        self.assertNotIn('data-action="task-email"', page)
        response = self.tool_post(app, "/api/task/email", {"key": "0207000", "task_id": "p0207000-review_cpr_so"})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.launched, [])

    def test_email_action_launches_compose(self):
        data_dir = self.folder / ".projectdata"
        data_dir.mkdir()
        (data_dir / "parts_request.json").write_text(
            json.dumps({"sharepoint_url": "https://example.com/pr"}), encoding="utf-8"
        )
        app = self.tool_app(self.parts_tools(), self.parts_workflow(["--mode", "testing"], self.email_action()))
        page = app.test_client().get("/p/0207000", headers=HOST).get_data(as_text=True)
        self.assertIn('data-action="task-email"', page)
        response = self.tool_post(app, "/api/task/email", {"key": "0207000", "task_id": "p0207000-review_cpr_so"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["launched"], str(self.exe))
        self.assertEqual(
            self.launched,
            [[str(self.exe), "--project-folder", str(self.folder), "--compose-email", "testing"]],
        )

    def test_apply_update_keeps_task_launch(self):
        path = self.root / "keep.md"
        path.write_text(
            NOTE_TEXT.replace(
                'team: ["A B"]\n',
                'team: ["A B"]\ntask_launch:\n  review_cpr_so: "C:\\\\tools\\\\app.exe"\n',
            ),
            encoding="utf-8",
        )
        changed, _diff = notes.apply_update(path, {}, [], date(2026, 11, 13))
        self.assertTrue(changed)
        data, _raw, _body = notes.split_frontmatter(notes.read_text(path)[0])
        self.assertEqual(data["task_launch"], {"review_cpr_so": "C:\\tools\\app.exe"})


class CompliancePartLaunchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.vault = self.root / "vault"
        self.vault.mkdir()
        self.folder = self.vault / "Acme SO-1 0207000"
        self.folder.mkdir()
        self.note = self.folder / "Acme SO-1 0207000.md"
        self.tpl = self.root / "tpl"
        (self.tpl / "Generic Test Checklists").mkdir(parents=True)
        (self.tpl / "Apps Plan").mkdir(parents=True)
        make_docx(
            self.tpl / "Generic Test Checklists" / "APE Custom 020XXXX Compliance_V1.0.3.docx",
            PART_PARAGRAPH + DESCRIPTION_PARAGRAPH,
        )
        (self.tpl / "Apps Plan" / "Applications Development Plan Template v3.6.docx").write_bytes(b"adp")
        self.rules_path = self.root / "rules.yaml"
        self.rules_path.write_text(
            yaml.safe_dump(
                {
                    "stages": ["Pre-Fabrication", "System Test", "Closeout", "Completion"],
                    "workflow": [
                        {
                            "id": "p0207000-review_cpr_so",
                            "stage": "Pre-Fabrication",
                            "title": "Compliance",
                            "launch": "file:compliance",
                        },
                        {
                            "id": "p0207000-apps_plan",
                            "stage": "Pre-Fabrication",
                            "title": "Apps plan",
                            "launch": "file:apps_plan",
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )
        self.state_path = self.root / "state.json"
        self.snapshot_path = self.root / "snapshot.json"
        self.config_path = self.root / "config.yaml"
        self.cfg = {
            "vault": str(self.vault),
            "exclude_folders": ["General"],
            "state_path": str(self.state_path),
            "snapshot_path": str(self.snapshot_path),
            "log_path": str(self.root / "last_run.log"),
            "backup_root": str(self.root / "backups"),
            "templates_dir": str(self.root / "templates"),
            "rules_path": str(self.rules_path),
            "templates_root": str(self.tpl),
            "project_files": example_project_files(),
            "me": {"name": "Anthony Zunino"},
            "hub": {"port": 8765, "refresh_minutes": 15, "toast": False},
        }
        self.config_path.write_text(yaml.safe_dump(self.cfg), encoding="utf-8")
        self.state_path.write_text(
            json.dumps({"pending": {}, "unmatched": [], "email_overrides": {}, "due_overrides": {}}),
            encoding="utf-8",
        )
        self.snapshot_path.write_text(json.dumps(self.snapshot()), encoding="utf-8")
        self.launched = []
        self.app = create_app(self.config_path, port=8765, no_refresh=True, runner=lambda: 0)
        self.app.testing = True
        self.app.config["LAUNCHER"] = self.launched.append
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
                    "links": [],
                    "triggers": {},
                    "tasks": [
                        {
                            "id": "p0207000-review_cpr_so",
                            "title": "Compliance",
                            "stage": "Pre-Fabrication",
                            "due": "2026-11-02",
                            "status": "open",
                            "mark": " ",
                            "source": "tracker",
                        },
                        {
                            "id": "p0207000-apps_plan",
                            "title": "Apps plan",
                            "stage": "Pre-Fabrication",
                            "due": "2026-11-02",
                            "status": "open",
                            "mark": " ",
                            "source": "tracker",
                        },
                    ],
                    "emails": [],
                }
            ],
            "pending": [],
            "unmatched": [],
        }

    def write_note(self, parts) -> None:
        lines = [
            "---",
            'project_no: "0207000"',
            "so: []",
            'qte: ["QTE-1"]',
            'customer: "Acme"',
            'project_document: "Compliance"',
        ]
        if parts is not None:
            lines.append("custom_parts:")
            for part in parts:
                lines.append("- part_number: '%s'" % part["part_number"])
                lines.append("  name: '%s'" % part["name"])
        lines += ["---", "", "body", ""]
        self.note.write_text("\n".join(lines), encoding="utf-8")

    def post(self, url: str, payload: dict):
        headers = dict(HOST)
        headers["X-Hub-Token"] = self.token
        headers["Origin"] = ORIGIN
        return self.client.post(url, json=payload, headers=headers)

    def launch(self, parts=None, task_id: str = "p0207000-review_cpr_so"):
        payload = {"key": "0207000", "task_id": task_id}
        if parts is not None:
            payload["parts"] = parts
        return self.post("/api/task/launch", payload)

    def test_no_custom_parts_copies_generic_file_with_hint(self):
        self.write_note(None)
        response = self.launch()
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        dest = self.folder / "APE Custom 0207000 Compliance_V1.0.0.docx"
        self.assertEqual(data["created"], [str(dest)])
        self.assertIn("No 020 custom parts", data["hint"])
        self.assertEqual(self.launched, [str(dest)])

    def test_single_part_is_used_without_asking(self):
        self.write_note([{"part_number": "0201234", "name": "Test Carrier"}])
        response = self.launch()
        self.assertEqual(response.status_code, 200)
        dest = self.folder / "APE Custom 0201234 Compliance_V1.0.0.docx"
        self.assertEqual(response.get_json()["created"], [str(dest)])
        self.assertEqual(self.launched, [str(dest)])
        xml = document_xml(dest)
        self.assertIn("0201234", xml)
        self.assertIn("Test Carrier", xml)

    def test_two_parts_ask_then_open_only_the_chosen(self):
        self.write_note(
            [{"part_number": "0201234", "name": "Test Carrier"}, {"part_number": "0207777", "name": "Nest"}]
        )
        response = self.launch()
        self.assertEqual(response.status_code, 400)
        data = response.get_json()
        self.assertEqual(data["error"], "Choose the 020 parts to generate")
        self.assertEqual([row["part_number"] for row in data["choose_parts"]], ["0201234", "0207777"])
        self.assertEqual([row["exists"] for row in data["choose_parts"]], [False, False])
        self.assertEqual(self.launched, [])
        response = self.launch(["0207777"])
        self.assertEqual(response.status_code, 200)
        dest = self.folder / "APE Custom 0207777 Compliance_V1.0.0.docx"
        self.assertEqual(response.get_json()["created"], [str(dest)])
        self.assertEqual(self.launched, [str(dest)])

    def test_existing_project_form_does_not_skip_part_generation(self):
        old = self.folder / "APE Custom 0207000 Compliance_V1.0.0.docx"
        old.write_bytes(b"old")
        self.write_note(
            [{"part_number": "0201234", "name": "Test Carrier"}, {"part_number": "0207777", "name": "Nest"}]
        )
        response = self.launch()
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            [row["part_number"] for row in response.get_json()["choose_parts"]], ["0201234", "0207777"]
        )
        self.assertEqual(self.launched, [])
        response = self.launch(["0201234"])
        self.assertEqual(response.status_code, 200)
        dest = self.folder / "APE Custom 0201234 Compliance_V1.0.0.docx"
        self.assertEqual(response.get_json()["created"], [str(dest)])
        self.assertIn("Test Carrier", document_xml(dest))
        self.assertEqual(old.read_bytes(), b"old")

    def test_existing_part_form_is_marked_and_reopened(self):
        self.write_note(
            [{"part_number": "0201234", "name": "Test Carrier"}, {"part_number": "0207777", "name": "Nest"}]
        )
        self.launch(["0201234"])
        self.launched.clear()
        response = self.launch()
        self.assertEqual([row["exists"] for row in response.get_json()["choose_parts"]], [True, False])
        response = self.launch(["0201234"])
        dest = self.folder / "APE Custom 0201234 Compliance_V1.0.0.docx"
        self.assertEqual(response.get_json()["existing"], [str(dest)])
        self.assertEqual(self.launched, [str(dest)])

    def test_both_parts_open_two_files(self):
        self.write_note(
            [{"part_number": "0201234", "name": "Test Carrier"}, {"part_number": "0207777", "name": "Nest"}]
        )
        response = self.launch(["0201234", "0207777"])
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(len(data["created"]), 2)
        self.assertEqual(data["launched"], str(self.folder / "APE Custom 0201234 Compliance_V1.0.0.docx"))
        self.assertEqual(len(self.launched), 2)

    def test_unknown_part_and_empty_selection(self):
        self.write_note(
            [{"part_number": "0201234", "name": "Test Carrier"}, {"part_number": "0207777", "name": "Nest"}]
        )
        self.assertEqual(self.launch(["0209999"]).status_code, 400)
        self.assertEqual(self.launch([]).status_code, 400)
        self.assertEqual(self.launched, [])

    def test_apps_plan_unchanged(self):
        self.write_note([{"part_number": "0201234", "name": "Test Carrier"}])
        response = self.launch(task_id="p0207000-apps_plan")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        dest = self.folder / "Applications Development Plan QTE-1.docx"
        self.assertEqual(data["created"], [str(dest)])
        self.assertNotIn("parts", data)
        self.assertNotIn("hint", data)
        self.assertEqual(self.launched, [str(dest)])


class PartsRequestLinkTests(unittest.TestCase):
    def test_link_from_parts_request_json(self):
        from tracker.models import Project
        from tracker.tracker import parts_request_link

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "Acme SO-1 0207000"
            data_dir = folder / ".projectdata"
            data_dir.mkdir(parents=True)
            project = Project(folder=str(folder), name="Acme SO-1 0207000", project_no="0207000")
            self.assertEqual(parts_request_link(project), "")
            (data_dir / "parts_request.json").write_text(
                json.dumps({"sharepoint_url": "https://example.com/pr"}), encoding="utf-8"
            )
            self.assertEqual(parts_request_link(project), "https://example.com/pr")
            (data_dir / "parts_request.json").write_text(
                json.dumps({"sharepoint_url": "not-a-url"}), encoding="utf-8"
            )
            self.assertEqual(parts_request_link(project), "")


class LauncherFocusTests(unittest.TestCase):
    def test_exe_launch_raises_window_of_new_process(self):
        from unittest import mock

        from tracker.hub import app as app_mod

        proc = mock.Mock(pid=4321)
        with mock.patch.object(app_mod.subprocess, "Popen", return_value=proc) as popen, \
                mock.patch.object(app_mod.winfocus, "top_windows", return_value={1: 2}), \
                mock.patch.object(app_mod.winfocus, "raise_after_launch") as raise_after:
            app_mod.launcher("C:\\tools\\app.exe")
        popen.assert_called_once()
        raise_after.assert_called_once_with({1: 2}, 4321)

    def test_file_launch_raises_any_new_window(self):
        from unittest import mock

        from tracker.hub import app as app_mod

        with mock.patch.object(app_mod.os, "startfile", create=True) as startfile, \
                mock.patch.object(app_mod.winfocus, "top_windows", return_value={}), \
                mock.patch.object(app_mod.winfocus, "raise_after_launch") as raise_after:
            app_mod.launcher("C:\\docs\\plan.xlsx")
        startfile.assert_called_once_with("C:\\docs\\plan.xlsx")
        raise_after.assert_called_once_with({})

    def test_find_launched_window_prefers_process_tree(self):
        from unittest import mock

        from tracker.hub import winfocus

        with mock.patch.object(winfocus, "top_windows", return_value={10: 1, 20: 99, 30: 7}), \
                mock.patch.object(winfocus, "process_tree", return_value={5, 7}):
            self.assertEqual(winfocus.find_launched_window({10: 1}, 5, timeout=1), 30)


class LaunchKeyTests(unittest.TestCase):
    def test_hyphenated_project_number_maps_to_step_id(self):
        from tracker.hub.app import _launch_keys

        self.assertEqual(_launch_keys("p0207869-review_cpr_so"), ("p0207869-review_cpr_so", "review_cpr_so"))
        self.assertEqual(_launch_keys("pPRJ-009116-review_cpr_so"), ("pPRJ-009116-review_cpr_so", "review_cpr_so"))


class TestDateTests(unittest.TestCase):
    def rules(self):
        from tracker import rules as rules_mod

        return rules_mod.load_rules(ROOT / "tracker" / "rules.yaml")

    def test_schedule_test_date_picks_testing_row(self):
        from tracker.tracker import schedule_test_date

        rows = [
            {"name": "Send List of SO Parts Needed for Testing", "start": "2026-11-20", "finish": "2026-11-21"},
            {"name": "Pre-FAT", "start": "2026-12-01", "finish": "2026-12-02"},
            {"name": "Testing", "start": "2026-12-15", "finish": "2026-12-19"},
        ]
        self.assertEqual(schedule_test_date(self.rules(), rows), "2026-12-15")

    def test_schedule_test_date_without_testing_row(self):
        from tracker.tracker import schedule_test_date

        self.assertEqual(
            schedule_test_date(self.rules(), [{"name": "Pre-FAT", "start": "2026-12-01", "finish": "2026-12-02"}]),
            "",
        )
        self.assertEqual(schedule_test_date(self.rules(), []), "")
        self.assertEqual(schedule_test_date(self.rules(), None), "")

    def test_project_payload_dates_test(self):
        from tracker.hub.project_handoff import project_payload

        payload = project_payload({"name": "Acme", "project_no": "0207000", "test_date": "2026-12-15"})
        self.assertEqual(payload["dates"]["test"], "2026-12-15")
        self.assertNotIn("test", project_payload({"name": "Acme"})["dates"])


if __name__ == "__main__":
    unittest.main()
