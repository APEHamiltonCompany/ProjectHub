from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tracker.sources import eml_folder


class FakeMsg:
    subject = "TRT | Invetech"
    sender = "a@b.com"
    to = "c@d.com"
    cc = ""
    date = None
    messageId = "<id-1>"

    def __init__(self, raw=b"Hi TRT \x92 thanks \x97 done", html=None):
        self._raw = raw
        self._html = html

    @property
    def body(self):
        raise UnicodeDecodeError("utf-8", b"\x92", 0, 1, "invalid start byte")

    @property
    def htmlBody(self):
        return self._html

    def getStream(self, name):
        return self._raw if name.endswith("1E") else None

    def close(self):
        pass


class BrokenMsg(FakeMsg):
    @property
    def subject(self):
        raise ValueError("broken")


class MsgFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        (self.folder / "a.msg").write_bytes(b"x")

    def tearDown(self):
        self.tmp.cleanup()

    def _patch(self, factory):
        fake = mock.MagicMock()
        fake.Message.side_effect = factory
        return mock.patch.dict("sys.modules", {"extract_msg": fake})

    def test_ansi_body_falls_back_to_cp1252(self):
        with self._patch(lambda path: FakeMsg()):
            parsed = eml_folder.parse_msg(self.folder / "a.msg")
        self.assertIsNotNone(parsed)
        self.assertIn("\u2019", parsed.body_text)
        self.assertIn("\u2014", parsed.body_text)

    def test_html_used_when_no_text_stream(self):
        with self._patch(lambda path: FakeMsg(raw=None, html=b"<p>Hello</p>")):
            parsed = eml_folder.parse_msg(self.folder / "a.msg")
        self.assertEqual(parsed.body_text, "Hello")

    def test_unreadable_file_is_skipped_not_fatal(self):
        (self.folder / "b.msg").write_bytes(b"x")
        calls = []

        def factory(path):
            calls.append(path)
            return BrokenMsg() if path.endswith("a.msg") else FakeMsg()

        with self._patch(factory):
            emails = eml_folder.collect([self.folder], since_days=36500)
        self.assertEqual(len(calls), 2)
        self.assertEqual([e.subject for e in emails], ["TRT | Invetech"])

    def test_collect_survives_parser_exception(self):
        with mock.patch.object(eml_folder, "parse_file", side_effect=RuntimeError("boom")):
            self.assertEqual(eml_folder.collect([self.folder]), [])


if __name__ == "__main__":
    unittest.main()
