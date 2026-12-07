"""Tests for watcher.py and get_token.py. Standard library only:

    python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import get_token  # noqa: E402
import watcher as w  # noqa: E402
from mock_moodle import (ASSIGNMENT, CLASS_TITLE, DISCUSSION, GRADE, NOTIFICATION,  # noqa: E402
                         SENSITIVE, MockServer)

CLEAN_ENV = {k: v for k, v in os.environ.items()
             if not k.startswith(("MOODLE_", "CHAT_", "SLACK_", "CLASS_", "TOKEN_", "WATCH_"))}


class Harness:
    """Runs watcher.run() in-process with a fake clock and a capturing chat."""

    def __init__(self, test: unittest.TestCase, flavor="slack"):
        self.mock = MockServer()
        test.addCleanup(self.mock.close)
        self.moodle = w.Moodle(self.mock.url, "token", timeout=0.5, retries=2, retry_delay=0)
        self.dir = tempfile.mkdtemp()
        self.state = os.path.join(self.dir, "state.json")
        self.flavor = flavor
        self.slept: list[int] = []

    def run(self, offset=0, sched=None, digest=False):
        out: list[str] = []
        chat = w.Chat("http://unused", self.flavor, False)
        chat.send = out.append
        clock = [self.mock.now + offset]

        def sleep(sec):
            self.slept.append(sec)
            clock[0] += sec

        w.run(self.moodle, chat, self.state, force_digest=digest, now=clock[0],
              clock=lambda: clock[0], sleep=sleep, sched=sched)
        return out

    def load(self):
        with open(self.state) as f:
            return json.load(f)


class FakeSched:
    def __init__(self, fail=None):
        self.booked, self.cancelled, self.fail, self.made = {}, [], fail, {}

    def schedule(self, text, at):
        if self.fail:
            raise RuntimeError(self.fail)
        key = f"Q{len(self.made) + 1}"
        self.booked[key] = self.made[key] = (text, at)
        return key

    def cancel(self, key):
        self.cancelled.append(key)
        self.booked.pop(key, None)

    # class reminders and digests are booked side by side; tests look at one kind
    def classes(self):
        return {k: v for k, v in self.booked.items() if "digest" not in v[0]}

    def digests(self):
        return {k: v for k, v in self.booked.items() if "digest" in v[0]}

    def cancelled_classes(self):
        return [k for k in self.cancelled if "digest" not in self.made[k][0]]


# ----------------------------------------------------------------- privacy
class TestLogsNeverLeak(unittest.TestCase):
    """Runs watcher.py exactly like the GitHub workflow does (real HTTP to a mock
    Moodle and a mock webhook) and checks the run log holds no personal data,
    while the chat messages do."""

    def test_run_logs_and_state_hold_no_personal_data(self):
        mock = MockServer()
        self.addCleanup(mock.close)
        state = os.path.join(tempfile.mkdtemp(), "state.json")
        issued = (datetime.now(w.TZ).date() - timedelta(days=82)).isoformat()
        env = {**CLEAN_ENV, "MOODLE_URL": mock.url, "MOODLE_TOKEN": "t",
               "CHAT_WEBHOOK_URL": mock.url + "/hook", "CHAT_FLAVOR": "slack",
               "MOODLE_TOKEN_ISSUED": issued, "MOODLE_RETRIES": "1"}
        logs = ""
        for step in ("first run", "run with news", "outage", "outage", "recovered"):
            if step == "run with news":
                mock.add_news()
            mock.mode = "503" if step == "outage" else None
            r = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "watcher.py"),
                                "--state", state], env=env, capture_output=True, text=True,
                               timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            logs += r.stdout + r.stderr

        for s in SENSITIVE:
            self.assertNotIn(s, logs, f"run log leaked {s!r}:\n{logs}")
        self.assertIn("ok:", logs)
        self.assertIn("course contents", logs)  # failed section named, not its details

        with open(state) as f:
            state_text = f.read()
        for s in SENSITIVE:
            self.assertNotIn(s, state_text, f"state file holds {s!r}")

        chat = "\n".join(mock.posts)  # sanity: the details did reach the chat
        for s in (ASSIGNMENT, CLASS_TITLE, DISCUSSION, NOTIFICATION, GRADE,
                  "temporarily unavailable", "token expires in", "Can't reach Moodle",
                  "reachable again", "Couldn't read *course contents*"):
            self.assertIn(s, chat)


# ----------------------------------------------------------------- watcher
class TestAlerts(unittest.TestCase):
    def test_first_run_is_quiet_then_alerts_once(self):
        h = Harness(self)
        first = h.run()
        self.assertIn("connected", first[0])
        self.assertTrue(any("digest" in m for m in first))
        self.assertEqual(h.run(offset=60), [])  # nothing new, digest already sent

        h.mock.add_news()
        alerts = "\n".join(h.run(offset=120))
        for s in (DISCUSSION, NOTIFICATION, GRADE, "due date moved"):
            self.assertIn(s, alerts)
        self.assertEqual(h.run(offset=180), [])  # no repeats

    def test_grades_are_hashed_and_old_plaintext_state_migrates(self):
        h = Harness(self)
        h.run()
        h.mock.add_news()
        h.run(offset=60)
        st = h.load()
        self.assertTrue(all(w.is_hash(v) for v in st["grades"].values()))
        st["grades"] = {k: GRADE for k in st["grades"]}  # old format
        with open(h.state, "w") as f:
            json.dump(st, f)
        self.assertFalse(any("graded" in m for m in h.run(offset=120)))

    def test_keyed_hashes_and_quiet_rebaseline_on_new_key(self):
        self.addCleanup(setattr, w, "HASH_KEY", w.HASH_KEY)
        h = Harness(self)
        h.run()
        h.mock.add_news()
        h.run(offset=60)  # grade recorded with the unkeyed hash
        plain = h.load()["grades"]
        w.HASH_KEY = b"k" * 32  # e.g. a renewed token
        self.assertNotEqual(w.h(GRADE), hashlib.sha256(GRADE.encode()).hexdigest()[:16])
        out = h.run(offset=120)
        self.assertFalse(any("graded" in m or "changed to" in m for m in out))  # no false alert
        self.assertNotEqual(h.load()["grades"], plain)  # now keyed
        h.mock.world["grades"].append({"id": 8, "itemname": "Quiz", "graderaw": 5,
                                       "gradeformatted": "5,00"})
        self.assertTrue(any("Quiz graded" in m for m in h.run(offset=180)))

    def test_mattermost_and_discord_formatting(self):
        for flavor in ("mattermost", "discord"):
            h = Harness(self, flavor)
            h.run()
            h.mock.add_news()
            text = "\n".join(h.run(offset=60))
            self.assertIn(f"**{GRADE}**", text)
            self.assertIn(f"[{DISCUSSION}](", text)

    def test_chunks_fit_the_platform_limit(self):
        chat = w.Chat("x", "discord", False)
        self.assertTrue(all(len(c) <= 1900 for c in chat._chunks("\n".join(["y" * 300] * 40))))


class TestMoodleUnreachable(unittest.TestCase):
    def down(self, mode, runs=2):
        h = Harness(self)
        h.mock.fail = {}
        h.run()  # healthy first run
        h.mock.mode = mode
        return h, [h.run(offset=1800 * (i + 1)) for i in range(runs)]

    def test_one_blip_is_quiet_and_recovers_silently(self):
        h, (first,) = self.down("503", runs=1)
        self.assertEqual(first, [])
        h.mock.mode = None
        self.assertEqual(h.run(offset=3600), [])  # never alerted, so no "back" message
        self.assertNotIn("down", h.load())

    def test_alert_after_two_failures_remind_every_6h_then_recovery(self):
        h, (first, second) = self.down("503")
        self.assertEqual(first, [])
        self.assertEqual(len(second), 1)
        self.assertIn("Can't reach Moodle since", second[0])
        self.assertIn("HTTP 503", second[0])
        self.assertIn("2 checks in a row", second[0])
        self.assertEqual(h.run(offset=3 * 3600), [])            # reminder not due yet
        self.assertIn("Can't reach Moodle", h.run(offset=8 * 3600)[0])  # 6 h later
        h.mock.mode = None
        back = h.run(offset=9 * 3600)
        self.assertIn("Moodle reachable again", back[0])
        self.assertIn("down ~8.5 h", back[0])
        self.assertNotIn("down", h.load())

    def test_timeout(self):
        _, (_, second) = self.down("timeout")
        self.assertIn("(timeout,", second[0])

    def test_html_maintenance_page(self):
        _, (_, second) = self.down("html")
        self.assertIn("Moodle is in maintenance", second[0])
        self.assertIn("maintenance page", second[0])

    def test_sitemaintenance_errorcode(self):
        _, (_, second) = self.down("sitemaintenance")
        self.assertIn("Moodle is in maintenance", second[0])

    def test_maintenance_message_from_public_config(self):
        h = Harness(self)
        h.mock.fail = {}
        h.run()
        h.mock.mode = "503"
        h.mock.maintenance = {"maintenanceenabled": 1,
                              "maintenancemessage": "<p>Back at <b>18:00</b> &amp; thanks</p>"}
        h.run(offset=1800)
        msg = h.run(offset=3600)[0]
        self.assertIn("Moodle is in maintenance", msg)
        self.assertIn("maintenance mode", msg)
        self.assertIn("Back at 18:00 &amp; thanks", msg)  # HTML stripped, Slack-escaped

    def test_section_failing_three_runs_alerts_once(self):
        h = Harness(self)  # mock fails "course contents" every run
        outs = [h.run(offset=1800 * i) for i in range(5)]
        streak = [m for out in outs for m in out if m.startswith("⚠️ Couldn't read *")]
        self.assertEqual(len(streak), 1)
        self.assertIn("*course contents* for ~1 h", streak[0])
        self.assertIn("temporarily unavailable", streak[0])
        h.mock.fail = {}
        h.run(offset=1800 * 5)
        self.assertEqual(h.load()["section_fail"], {})

    def test_chat_failure_fails_the_run(self):
        mock = MockServer()
        self.addCleanup(mock.close)
        mock.hook_status = 500
        env = {**CLEAN_ENV, "MOODLE_URL": mock.url, "MOODLE_TOKEN": "t",
               "CHAT_WEBHOOK_URL": mock.url + "/hook"}
        r = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "watcher.py"), "--state",
                            os.path.join(tempfile.mkdtemp(), "s.json")], env=env,
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 1)
        self.assertIn("Couldn't post to chat (HTTP 500)", r.stderr)
        self.assertNotIn(mock.url, r.stdout + r.stderr)


class TestClasses(unittest.TestCase):
    def test_reminder_sent_without_waiting_when_due(self):
        h = Harness(self)
        out = h.run()
        self.assertTrue(any("Class in 25 min" in m for m in out))
        self.assertEqual(h.slept, [])
        self.assertFalse(any("Class in" in m for m in h.run(offset=60)))

    def test_run_waits_for_exact_reminder_time(self):
        h = Harness(self)
        h.mock.world["cal"][0]["timestart"] = h.mock.now + 50 * 60
        out = h.run()
        self.assertEqual(h.slept, [20 * 60])
        self.assertTrue(any("Class in 30 min" in m for m in out))

    def test_far_class_is_left_for_a_later_run(self):
        h = Harness(self)
        h.mock.world["cal"][0]["timestart"] = h.mock.now + 3 * 3600
        out = h.run()
        self.assertEqual(h.slept, [])
        self.assertFalse(any("Class in" in m for m in out))

    def test_class_is_in_digest_not_in_deadlines(self):
        h = Harness(self)
        h.mock.world["events"].append({"id": 2, "name": CLASS_TITLE, "modulename": "attendance",
                                       "timesort": h.mock.now + 3600, "course": {}})
        digest = next(m for m in h.run() if "digest" in m)
        classes, deadlines = digest.split("Due in the next")
        self.assertIn(CLASS_TITLE, classes)
        self.assertNotIn(CLASS_TITLE, deadlines)

    def test_slack_booking_exact_time_and_cancel_on_move(self):
        h = Harness(self)
        start = h.mock.now + 5 * 3600
        h.mock.world["cal"][0]["timestart"] = start
        sched = FakeSched()
        out = h.run(sched=sched)
        self.assertEqual([at for _, at in sched.classes().values()], [start - 1800])
        self.assertFalse(any("Class in" in m for m in out))
        h.run(offset=60, sched=sched)
        self.assertEqual(len(sched.classes()), 1)  # not booked twice
        first_key = next(iter(sched.classes()))
        h.mock.world["cal"][0]["timestart"] = start + 3600  # class moved
        h.run(offset=120, sched=sched)
        self.assertEqual(sched.cancelled_classes(), [first_key])
        self.assertEqual([at for _, at in sched.classes().values()], [start + 3600 - 1800])

    def test_digest_is_booked_at_the_digest_hour(self):
        h = Harness(self)
        sched = FakeSched()
        h.run(sched=sched)  # first run sends a digest now and books the next one
        (text, at), = sched.digests().values()
        local = datetime.fromtimestamp(at, w.TZ)
        self.assertEqual((local.hour, local.minute), (w.DIGEST_HOUR, 0))
        self.assertGreater(at, h.mock.now)
        self.assertIn("digest", text)
        # a later run re-books it with fresh content: still exactly one booking
        h.run(offset=600, sched=sched)
        self.assertEqual([a for _, a in sched.digests().values()], [at])
        # once Slack has posted it, no run sends a second digest that day
        out = h.run(offset=at - h.mock.now + 3600, sched=sched)
        self.assertFalse(any("digest" in m for m in out))
        self.assertEqual(h.load()["last_digest"], local.date().isoformat())
        # (real Slack drops a message once posted; the fake keeps it, so look ahead only)
        (nxt,) = [a for _, a in sched.digests().values() if a > at]
        self.assertEqual(nxt, w.next_digest_slot(at + 3600))

    def test_digest_booking_failure_falls_back_to_sending(self):
        h = Harness(self)
        h.run(sched=FakeSched(fail="not_in_channel"))
        st = h.load()
        st["last_digest"] = "2000-01-01"
        with open(h.state, "w") as f:
            json.dump(st, f)
        late = w.next_digest_slot(h.mock.now) + 3600 - h.mock.now  # an hour after the slot
        out = h.run(offset=late, sched=FakeSched(fail="not_in_channel"))
        self.assertTrue(any("digest" in m for m in out))

    def test_next_digest_slot(self):
        day = datetime(2026, 12, 7, tzinfo=w.TZ)
        before = int(day.replace(hour=w.DIGEST_HOUR - 1).timestamp())
        after = int(day.replace(hour=w.DIGEST_HOUR, minute=30).timestamp())
        slot = int(day.replace(hour=w.DIGEST_HOUR).timestamp())
        self.assertEqual(w.next_digest_slot(before), slot)
        self.assertEqual(w.next_digest_slot(after), slot + 86400)
        self.assertEqual(w.next_digest_slot(before, skip_day="2026-12-07"), slot + 86400)

    def test_booking_failure_falls_back_to_waiting(self):
        h = Harness(self)
        h.mock.world["cal"][0]["timestart"] = h.mock.now + 50 * 60
        out = h.run(sched=FakeSched(fail="not_in_channel"))
        self.assertEqual(h.slept, [20 * 60])
        self.assertTrue(any("Class in 30 min" in m for m in out))

    def test_parse_ics(self):
        ics = ("BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:x1\r\nSUMMARY:ML\\, lecture\r\n"
               "DTSTART;TZID=Europe/Vilnius:20261207T101500\r\nDTEND;TZID=Europe/Vilnius:"
               "20261207T115000\r\nLOCATION:SRL-I\r\n  401\r\nEND:VEVENT\r\n"
               "BEGIN:VEVENT\r\nSUMMARY:UTC\r\nDTSTART:20261207T080000Z\r\nEND:VEVENT\r\n"
               "BEGIN:VEVENT\r\nSUMMARY:All day\r\nDTSTART;VALUE=DATE:20261207\r\nEND:VEVENT\r\n"
               "BEGIN:VEVENT\r\nSUMMARY:NY\r\nDTSTART;TZID=America/New_York:20261207T090000\r\n"
               "END:VEVENT\r\nEND:VCALENDAR\r\n")
        ev = w.parse_ics(ics)
        self.assertEqual([e["summary"] for e in ev], ["ML, lecture", "UTC", "NY"])
        self.assertEqual(ev[0]["location"], "SRL-I 401")
        self.assertEqual([w.hm(e["start"]) for e in ev], ["10:15", "10:00", "16:00"])


class TestToken(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, w, "TOKEN_ISSUED", w.TOKEN_ISSUED)
        self.addCleanup(setattr, w, "TOKEN_EXPIRES", w.TOKEN_EXPIRES)

    def test_expiry_estimate_and_override(self):
        today = datetime.now(w.TZ).date()
        w.TOKEN_ISSUED, w.TOKEN_EXPIRES = "", ""
        self.assertEqual(w.token_days_left(today), (None, False))
        w.TOKEN_ISSUED = (today - timedelta(days=80)).isoformat()
        self.assertEqual(w.token_days_left(today), (4, True))
        w.TOKEN_EXPIRES = (today + timedelta(days=10)).isoformat()
        self.assertEqual(w.token_days_left(today), (10, False))
        w.TOKEN_EXPIRES = "not-a-date"
        self.assertEqual(w.token_days_left(today), (None, False))

    def test_expiry_warning_once_a_day(self):
        h = Harness(self)
        h.mock.fail = {}
        h.run()  # first run + digest
        w.TOKEN_ISSUED = (datetime.now(w.TZ).date() - timedelta(days=82)).isoformat()
        w.TOKEN_EXPIRES = ""
        out = h.run(offset=60)
        self.assertEqual(len(out), 1)
        self.assertIn("expires in ~2 days (estimated)", out[0])
        self.assertEqual(h.run(offset=120), [])

    def test_invalid_token_alerts_once_a_day(self):
        h = Harness(self)
        real_answer = h.mock.answer

        def answer(fn, form):
            if fn == "core_webservice_get_site_info":
                return {"exception": "x", "errorcode": "invalidtoken", "message": "bad"}
            return real_answer(fn, form)
        h.mock.answer = answer
        self.assertIn("expired or revoked", h.run()[0])
        self.assertEqual(h.run(offset=60), [])

    def test_get_token_decode_checks_signature(self):
        site, passport = get_token.DEFAULT_SITE, "abc123"
        sig = hashlib.md5((site + passport).encode()).hexdigest()
        enc = base64.b64encode(f"{sig}:::TOK123:::priv".encode()).decode()
        self.assertEqual(get_token.decode(f"moodlemobile://token={enc}", passport, site), "TOK123")
        self.assertEqual(get_token.decode(enc.rstrip("="), passport, site), "TOK123")
        with self.assertRaises(SystemExit):
            get_token.decode(f"moodlemobile://token={enc}", "other", site)


class TestSetup(unittest.TestCase):
    def test_empty_settings_mean_defaults(self):
        code = ("import sys; sys.path.insert(0, %r); import watcher as w; "
                "print(w.SITE, w.TZ, w.DIGEST_HOUR, w.CLASS_LEAD, w.TOKEN_LIFETIME_DAYS)" % ROOT)
        env = {**CLEAN_ENV, "MOODLE_URL": "", "WATCH_TZ": "", "DIGEST_HOUR": "",
               "CLASS_LEAD_MIN": " ", "TOKEN_LIFETIME_DAYS": ""}
        r = subprocess.run([sys.executable, "-I", "-c", code], env=env, capture_output=True, text=True)
        self.assertEqual(r.stdout.split(), ["https://moodle.vilniustech.lt", "Europe/Vilnius",
                                            "8", "1800", "84"], r.stderr)

    def test_skips_cleanly_without_secrets(self):
        state = os.path.join(tempfile.mkdtemp(), "state.json")
        r = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "watcher.py"), "--state", state],
                           env=CLEAN_ENV, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        self.assertIn("skipping", r.stdout)
        self.assertFalse(os.path.exists(state))

    def test_only_read_only_moodle_functions(self):
        with self.assertRaises(ValueError):
            w.Moodle("http://x", "t").call("mod_assign_save_submission")
        self.assertEqual(w.flatten({"ids": [1, 2], "o": {"a": True}}),
                         [("ids[0]", "1"), ("ids[1]", "2"), ("o[a]", "1")])


if __name__ == "__main__":
    unittest.main()
