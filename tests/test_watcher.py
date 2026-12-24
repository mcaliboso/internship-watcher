import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import watcher as w

CFG = json.loads((w.ROOT / "config.json").read_text(encoding="utf-8"))
BOARD = "lever:acme"


def job(title="Software Engineer Intern", n=1, source=BOARD, places=("Boston, MA",), company="Acme", **kw):
    return w.make_job(source, company, title, f"https://example.com/{source}/{n}", places, **kw)


class FilterTests(unittest.TestCase):
    def ok(self, title, cfg=None, **kw):
        return w.Filters(dict(CFG, **(cfg or {}))).ok(job(title, **kw))

    def test_roles(self):
        for t in ("Software Engineer Intern", "Machine Learning Internship", "Data Science Co-op", "Full-Stack Intern"):
            self.assertTrue(self.ok(t), t)
        for t in ("Embedded Systems Intern", "FPGA Intern", "Electrical Engineering Co-op", "RF Hardware Intern",
                  "Digital IC Design Intern"):
            self.assertTrue(self.ok(t), t)
        for t in ("Hardware Technical Program Management Intern", "Mechanical Engineering Intern", "Hardware Engineer"):
            self.assertFalse(self.ok(t), t)
        for t in ("Software Engineer", "Internal Tools Software Engineer", "International Data Lead", "Marketing Intern",
                  "AI Sales Intern", "Data Center Intern", "Software Intern - Summer 2020",
                  "ML Intern (PhD)", "Ph.D. Data Science Intern", "Doctoral AI Intern"):
            self.assertFalse(self.ok(t), t)
        self.assertTrue(self.ok("Software Engineer", is_intern=True))
        self.assertTrue(self.ok("Engineering Intern", category="Software"))

    def test_locations(self):
        us = {"us_only": True}
        for p in ("Boston, MA", "Remote", "New York", "United States", "San Mateo, CA, USA", "Palo Alto", "LA",
                  "San Jose - HQ", "Atlanta, Georgia", "Washington, D.C.", "Plano TX 75024", "Vancouver, WA", "London, KY",
                  "Albuquerque, New Mexico", "Ontario, CA", "In-Office", "Remote in UK; Texas", "Indianapolis, IN"):
            self.assertTrue(self.ok("Software Intern", us, places=[p]), p)
        for p in ("London, UK", "Toronto, ON, Canada", "Bengaluru, India", "Remote - Germany", "London", "Tokyo",
                  "Hybrid London", "Berlin, DE", "Pune, IN", "Toronto, ON, CA", "Vancouver, British Columbia",
                  "Paris; Zurich", "Hong Kong, Singapore"):
            self.assertFalse(self.ok("Software Intern", us, places=[p]), p)
        self.assertTrue(self.ok("Software Intern", {"us_only": True, "extra_locations": ["Toronto"]}, places=["Toronto, ON"]))


class KeyTests(unittest.TestCase):
    def test_same_job_same_key(self):
        u = "cffcc83a-eae1-4a8e-bbf7-f7b81a35b803"
        self.assertEqual(w.job_key(f"https://jobs.lever.co/k/{u}/apply?utm_source=x"), w.job_key(f"https://jobs.lever.co/k/{u}"))
        self.assertEqual(w.job_key("https://job-boards.greenhouse.io/a/jobs/123"), w.job_key("https://a.com/jobs?gh_jid=123"))
        self.assertEqual(w.job_key("https://boards.greenhouse.io/embed/job_app?for=a&token=123"), "gh:123")
        self.assertNotEqual(w.job_key("https://a.com/j?id=1"), w.job_key("https://a.com/j?id=2"))


class FlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state, self.sent, self.deliver = {}, [], True
        self.feed, self.board, self.cfg = [], [job(n=1)], dict(CFG, extra_boards=["https://jobs.lever.co/acme"])
        self.board_error = None

    def run_check(self):
        self.sent = []

        def notify(title, message, *a, **k):
            if self.deliver:
                self.sent.append((title, message))
            return self.deliver

        def board(*a):
            if self.board_error:
                raise self.board_error
            return self.board
        with mock.patch.object(w, "STATE_FILE", Path(self.tmp.name) / "state.json"), \
                mock.patch.object(w, "read_feed", lambda n: (self.feed if n == "simplify" else [], {})), \
                mock.patch.object(w, "read_board", board), mock.patch.object(w, "notify", notify), \
                mock.patch("builtins.print"):
            w.check(self.cfg, self.state)
        return self.sent

    def test_first_run_silent_then_alerts_once(self):
        self.assertEqual(self.run_check(), [])
        self.board.append(job("ML Intern", 2))
        self.assertEqual([t for t, _ in self.run_check()], ["Acme: ML Intern"])
        self.assertEqual(self.run_check(), [])

    def test_failed_notification_is_retried(self):
        self.run_check()
        self.board.append(job("ML Intern", 2))
        self.deliver = False
        self.run_check()
        self.deliver = True
        self.assertEqual(len(self.run_check()), 1)

    def test_outage_does_not_lose_or_repeat(self):
        self.run_check()
        self.board.append(job("ML Intern", 2))
        self.board_error = OSError("down")
        with self.assertRaises(SystemExit):
            self.run_check()
        self.board_error = None
        self.assertEqual(len(self.run_check()), 1)

    def test_other_source_not_repeated_but_same_source_is_new(self):
        self.run_check()
        self.feed = [job(n=9, source="simplify", company="Acme Inc.")]
        self.assertEqual(self.run_check(), [])
        self.board.append(job(n=10))
        self.assertEqual(len(self.run_check()), 1)

    def test_same_job_with_two_titles_alerts_once(self):
        self.run_check()
        self.board.append(job("ML Intern", 2))
        self.feed = [dict(self.board[-1], source="simplify", title="ML Intern (On-Site)")]
        self.assertEqual(len(self.run_check()), 1)
        self.assertEqual(self.run_check(), [])

    def test_locations_merge(self):
        self.run_check()
        self.board += [job("ML Intern", 2), job("ML Intern", 3, places=("Austin, TX",))]
        self.assertEqual(self.run_check(), [("Acme: ML Intern", "Boston, MA; Austin, TX")])

    def test_config_change_is_silent(self):
        self.run_check()
        self.board.append(job("Welding Intern", 2))
        self.assertEqual(self.run_check(), [])
        self.cfg = dict(self.cfg, role_keywords=self.cfg["role_keywords"] + ["welding"])
        self.assertEqual(self.run_check(), [])
        self.board.append(job("Welding Intern II", 3))
        self.assertEqual(len(self.run_check()), 1)

    def test_burst_becomes_digest_with_nothing_dropped(self):
        self.run_check()
        self.board += [job(f"ML Intern {'x' * 60} {i}", 100 + i) for i in range(80)]
        sent = self.run_check()
        text = "\n".join(t + m for t, m in sent)
        self.assertTrue(all(f"{'x' * 60} {i}" in text for i in range(80)))
        self.assertTrue(all(len(m.encode()) < 4096 for _, m in sent))
        self.assertLess(len(sent), 22)
        self.assertEqual(self.run_check(), [])


if __name__ == "__main__":
    unittest.main()
