import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

from tracker.models import Email
from tracker.sources import outlook_com


class ReadWindowTests(unittest.TestCase):
    cfg = {"outlook_com": {"enabled": True}, "holidays": [date(2026, 12, 24), "2026-12-25"]}

    def test_weekdays_inside_hours_only(self):
        self.assertTrue(outlook_com.read_window_open(self.cfg, datetime(2026, 12, 7, 5, 0)))
        self.assertTrue(outlook_com.read_window_open(self.cfg, datetime(2026, 12, 7, 16, 59)))
        self.assertFalse(outlook_com.read_window_open(self.cfg, datetime(2026, 12, 7, 4, 59)))
        self.assertFalse(outlook_com.read_window_open(self.cfg, datetime(2026, 12, 7, 17, 0)))

    def test_weekends_and_holidays_closed(self):
        self.assertFalse(outlook_com.read_window_open(self.cfg, datetime(2026, 12, 5, 10, 0)))
        self.assertFalse(outlook_com.read_window_open(self.cfg, datetime(2026, 12, 6, 10, 0)))
        self.assertFalse(outlook_com.read_window_open(self.cfg, datetime(2026, 12, 24, 10, 0)))
        self.assertFalse(outlook_com.read_window_open(self.cfg, datetime(2026, 12, 25, 10, 0)))

    def test_custom_and_blank_hours(self):
        custom = dict(self.cfg, outlook_com={"read_hours": "07:30-09:00"})
        self.assertTrue(outlook_com.read_window_open(custom, datetime(2026, 12, 7, 8, 0)))
        self.assertFalse(outlook_com.read_window_open(custom, datetime(2026, 12, 7, 9, 30)))
        anytime = dict(self.cfg, outlook_com={"read_hours": ""})
        self.assertTrue(outlook_com.read_window_open(anytime, datetime(2026, 12, 6, 23, 0)))


class OffHoursCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.cfg = {
            "outlook_com": {"enabled": True, "calendar": True, "cache_path": str(root / "outlook_cache.json")},
        }
        recent = datetime.now().astimezone() - timedelta(days=2)
        old = datetime.now().astimezone() - timedelta(days=400)
        mail = {
            eid: outlook_com._email_to_row(Email("m-" + eid, "Subj " + eid, "a", "b", "", when, "body", entry_id=eid))
            for eid, when in (("new", recent), ("old", old))
        }
        for row in mail.values():
            row["folder"] = "Inbox"
        outlook_com._save_cache(root / "outlook_cache.json", mail)
        event = Email("calendar:x:1", "Kickoff", "pm", "", "", recent, "", entry_id="e1", end=recent + timedelta(hours=1))
        outlook_com._save_cache(root / "outlook_calendar.json", {event.message_id: outlook_com._event_to_row(event)})

    def test_off_hours_reads_cache_without_outlook(self):
        with mock.patch.object(outlook_com, "read_window_open", return_value=False), mock.patch.object(
            outlook_com, "_namespace", side_effect=AssertionError("Outlook touched")
        ):
            emails = outlook_com.collect(self.cfg)
            events = outlook_com.collect_calendar(self.cfg)
        self.assertEqual([e.message_id for e in emails], ["m-new"])
        self.assertEqual(emails[0].source_path, "outlook:Inbox")
        self.assertEqual([e.subject for e in events], ["Kickoff"])
        self.assertEqual(events[0].end - events[0].date, timedelta(hours=1))

    def test_failed_read_falls_back_to_cache_in_same_run(self):
        from tracker import sources

        with mock.patch.object(outlook_com, "read_window_open", return_value=True), mock.patch.object(
            outlook_com, "_namespace", side_effect=RuntimeError("The operation failed.")
        ):
            emails = sources.collect_all(self.cfg)
        self.assertEqual(sorted(e.message_id for e in emails), ["calendar:x:1", "m-new"])
        self.assertTrue(outlook_com.backoff_state(self.cfg))


class FakeAppointment:
    Class = outlook_com.APPOINTMENT_ITEM

    def __init__(self, uid, start, modified, subject="Kickoff", body="SO-123456"):
        self.GlobalAppointmentID = uid
        self.EntryID = "e-" + uid
        self.Start = start
        self.End = start + timedelta(hours=1)
        self.LastModificationTime = modified
        self.Subject = subject
        self.Organizer = "pm"
        self.RequiredAttendees = ""
        self.OptionalAttendees = ""
        self._body = body
        self.body_reads = 0

    @property
    def Body(self):
        self.body_reads += 1
        return self._body


class FakeItems:
    def __init__(self, items):
        self.items = items
        self.filters = []
        self.IncludeRecurrences = False

    def Sort(self, _field):
        pass

    def Restrict(self, text):
        self.filters.append(text)
        return list(self.items)


class FakeNamespace:
    def __init__(self, items):
        self.items = items

    def GetDefaultFolder(self, _kind):
        return mock.Mock(Items=self.items)


class BackoffAndCalendarTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cfg = {"outlook_com": {"enabled": True, "calendar": True, "read_hours": "", "cache_path": str(self.root / "outlook_cache.json")}}

    def test_failure_pauses_reads_until_cleared(self):
        now = datetime(2026, 12, 7, 9, 0)
        outlook_com.note_failure(self.cfg, RuntimeError("Call was rejected by callee."), now)
        state = outlook_com.backoff_state(self.cfg, now + timedelta(minutes=30))
        self.assertIn("rejected", state["error"])
        self.assertEqual(outlook_com.backoff_state(self.cfg, now + timedelta(minutes=61)), {})
        with mock.patch.object(outlook_com, "backoff_state", return_value=state):
            self.assertTrue(outlook_com.cache_reason(self.cfg).startswith("paused after an Outlook error until 10:00"))
            with mock.patch.object(outlook_com, "_namespace", side_effect=AssertionError("Outlook touched")):
                self.assertEqual(outlook_com.collect(self.cfg), [])
        outlook_com.clear_backoff(self.cfg)
        self.assertFalse((self.root / "outlook_backoff.json").exists())
        off = dict(self.cfg, outlook_com=dict(self.cfg["outlook_com"], backoff_minutes=0))
        outlook_com.note_failure(off, RuntimeError("x"), now)
        self.assertFalse((self.root / "outlook_backoff.json").exists())

    def test_calendar_reuses_bodies_and_reads_changes_incrementally(self):
        start = datetime.now().replace(microsecond=0) + timedelta(days=1)
        stamp = datetime.now().replace(microsecond=0) - timedelta(days=3)
        first = [FakeAppointment("a", start, stamp), FakeAppointment("b", start + timedelta(days=1), stamp, "Review")]
        items = FakeItems(first)
        with mock.patch.object(outlook_com, "_namespace", return_value=FakeNamespace(items)):
            events = outlook_com.collect_calendar(self.cfg)
        self.assertEqual(len(events), 2)
        self.assertNotIn("LastModificationTime", items.filters[0])
        moved = FakeAppointment("a", start + timedelta(days=2), datetime.now().replace(microsecond=0), body="SO-999999")
        items = FakeItems([moved])
        with mock.patch.object(outlook_com, "_namespace", return_value=FakeNamespace(items)):
            events = outlook_com.collect_calendar(self.cfg)
        self.assertIn("LastModificationTime", items.filters[0])
        by_subject = {e.subject: e for e in events}
        self.assertEqual(sorted(by_subject), ["Kickoff", "Review"])
        self.assertEqual(by_subject["Kickoff"].date.date(), (start + timedelta(days=2)).date())
        self.assertEqual(by_subject["Kickoff"].body_text, "SO-999999")
        self.assertEqual(len(events), 2)
        cache = outlook_com._read_cache_file(self.root / "outlook_calendar.json")
        cache["meta"]["last_full"] = "2000-01-01T00:00:00"
        outlook_com._save_cache(self.root / "outlook_calendar.json", cache["items"], cache["meta"])
        again = [FakeAppointment("b", start + timedelta(days=1), stamp, "Review")]
        items = FakeItems(again)
        with mock.patch.object(outlook_com, "_namespace", return_value=FakeNamespace(items)):
            events = outlook_com.collect_calendar(self.cfg)
        self.assertNotIn("LastModificationTime", items.filters[0])
        self.assertEqual([e.subject for e in events], ["Review"])
        self.assertEqual(again[0].body_reads, 0)


class SaveItemTests(unittest.TestCase):
    def test_saves_unicode_msg(self):
        item = mock.MagicMock()
        outlook_app = mock.MagicMock()
        outlook_app.GetNamespace.return_value.GetItemFromID.return_value = item
        client = mock.MagicMock()
        client.Dispatch.return_value = outlook_app
        win32com = mock.MagicMock(client=client)
        modules = {"pythoncom": mock.MagicMock(), "win32com": win32com, "win32com.client": client}
        with mock.patch.dict("sys.modules", modules):
            outlook_com.save_item("E1", "C:/x/a.msg")
        item.SaveAs.assert_called_once_with("C:/x/a.msg", 9)


if __name__ == "__main__":
    unittest.main()
