from __future__ import annotations

from pathlib import Path

from tracker import project_context

WRITTEN_BY = "ProjectHub"
SHEET_FIELDS = (
    ("ae", "ae_name"),
    ("me", "me_name"),
    ("pm", "pm_name"),
    ("support", "support_name"),
    ("sales_manager", "sales_manager"),
    ("instrument", "instrument"),
    ("description", "description"),
    ("sk", "sk"),
    ("level", "level"),
)
LINK_FIELDS = ("sharepoint", "design_review", "cpr", "rmt")
DATE_FIELDS = ("assigned", "ship_date")


def _text(value) -> str:
    return str(value or "").strip()


def _list(value) -> list[str]:
    if isinstance(value, str):
        return [value] if value.strip() else []
    return [str(item) for item in value or [] if str(item).strip()]


def project_payload(project: dict) -> dict:
    data = project if isinstance(project, dict) else {}
    sheet = data.get("sheet") if isinstance(data.get("sheet"), dict) else {}
    triggers = data.get("triggers") if isinstance(data.get("triggers"), dict) else {}
    ape_sheet = {}
    for name, source in SHEET_FIELDS:
        value = _text(sheet.get(source))
        if value:
            ape_sheet[name] = value
    links = {}
    for name in LINK_FIELDS:
        value = _text(data.get(name))
        if value:
            links[name] = value
    dates = {}
    for name in DATE_FIELDS:
        value = _text(data.get(name))
        if value:
            dates[name] = value
    test_date = _text(data.get("test_date"))
    if test_date:
        dates["test"] = test_date
    work_order_firm = _text(triggers.get("work_order_firm"))
    if work_order_firm:
        dates["work_order_firm"] = work_order_firm
    project_no = _text(data.get("project_no"))
    return {
        "project_name": _text(data.get("name")),
        "project_no": project_no,
        "customer": _text(data.get("customer")),
        "so": _list(data.get("so")),
        "qte": _list(data.get("qte")),
        "level": _text(data.get("level")),
        "note_path": _text(data.get("note_path")),
        "folder": _text(data.get("folder")),
        "ape_sheet": ape_sheet,
        "links": links,
        "dates": dates,
        "team": _list(data.get("team")),
        "description": _text(sheet.get("description")) or _text(data.get("name")),
        "upper_level": _text(sheet.get("sk")) or project_no,
    }


def write_project_json(project: dict) -> Path | None:
    folder = _text((project or {}).get("folder"))
    if not folder:
        return None
    payload = project_payload(project)
    existing = project_context.load_project(folder) or {}
    links = existing.get("links") if isinstance(existing.get("links"), dict) else {}
    merged = dict(links)
    merged.update(payload.get("links") or {})
    data = dict(existing)
    data.update(payload)
    data["links"] = merged
    project_context.save_project(folder, data, written_by=WRITTEN_BY)
    return project_context.data_dir(folder) / project_context.PROJECT_FILE
