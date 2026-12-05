"""A tiny fake Moodle + chat webhook on localhost, for tests.

Every human-readable fixture string is listed in SENSITIVE, so tests can assert
that none of them ever reaches a run log (public repos have public logs).
"""
from __future__ import annotations

import json
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

USER = "Student Testname"
COURSE_FULL = "Secret Course Alpha (FMF)"
COURSE_SHORT = "SCA101, P. Zetaprof (T/P), EN"
ASSIGNMENT = "Assignment Omega-Kappa"
DISCUSSION = "Announcement Sigma-Rho"
DISCUSSION_BODY = "Exam moved to room Theta-9"
NOTIFICATION = "Notification Lambda-Mu"
GRADE = "97,31"
CLASS_TITLE = "Lecture Gamma-Delta"
MODULE = "Lecture Notes Epsilon"
LOCATION = "Room Kappa-404"

# Strings that must never appear in stdout/stderr. (Course name without "(FMF)"
# is what messages show; check both forms.)
SENSITIVE = [USER, COURSE_FULL, "Secret Course Alpha", COURSE_SHORT, ASSIGNMENT,
             DISCUSSION, DISCUSSION_BODY, NOTIFICATION, GRADE, CLASS_TITLE, MODULE,
             LOCATION, "Zetaprof"]


def world(now: int) -> dict:
    course = {"id": 42, "fullname": COURSE_FULL, "shortname": COURSE_SHORT}
    return {
        "courses": [{**course, "enddate": 0}],
        "events": [{"id": 1, "name": ASSIGNMENT + " is due", "timesort": now + 86400,
                    "modulename": "assign", "course": course, "url": "http://x/a"}],
        "assign": [{"id": 10, "cmid": 100, "name": ASSIGNMENT, "duedate": now + 86400}],
        "disc": [],
        "notif": [],
        "grades": [{"id": 7, "itemname": ASSIGNMENT, "graderaw": None}],
        # Starts in 25 min: the reminder is already due, so the run sends it without waiting.
        "cal": [{"id": 500, "name": CLASS_TITLE, "modulename": "attendance", "courseid": 42,
                 "timestart": now + 25 * 60, "timeduration": 5400, "eventtype": "attendance",
                 "location": LOCATION}],
    }


class MockServer:
    """Serves /webservice/rest/server.php and collects posts to /hook."""

    def __init__(self):
        self.now = int(time.time())
        self.world = world(self.now)
        self.posts: list[str] = []
        # Failure modes: None, "503", "html" (maintenance page), "timeout", "sitemaintenance"
        self.mode: str | None = None
        self.maintenance = {"maintenanceenabled": 0, "maintenancemessage": ""}
        self.hook_status = 200
        self.fail = {"core_course_get_contents":  # error text includes a course name
                     f"Course {COURSE_FULL} is temporarily unavailable"}
        mock = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):  # keep test output clean
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                if self.path == "/hook":
                    if mock.hook_status != 200:
                        return self.reply({"ok": False}, mock.hook_status)
                    payload = json.loads(body)
                    mock.posts.append(payload.get("text") or payload.get("content") or "")
                    return self.reply({"ok": True})
                if self.path.startswith("/lib/ajax/service-nologin.php"):
                    return self.reply([{"error": False, "data": {"sitename": "Mock Moodle",
                                                                  **mock.maintenance}}])
                if mock.mode == "timeout":
                    time.sleep(1.5)
                    return self.reply({})
                if mock.mode == "503":
                    return self.reply_html("<html><body>Service Unavailable</body></html>", 503)
                if mock.mode == "html":
                    return self.reply_html("<html><h1>Site under maintenance</h1></html>", 200)
                if mock.mode == "sitemaintenance":
                    return self.reply({"exception": "moodle_exception", "errorcode": "sitemaintenance",
                                       "message": "Site is under maintenance"})
                form = dict(urllib.parse.parse_qsl(body.decode()))
                self.reply(mock.answer(form.get("wsfunction", ""), form))

            def reply_html(self, html: str, status: int):
                data = html.encode()
                self.send_response(status)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def reply(self, obj, status=200):
                data = json.dumps(obj).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def answer(self, fn: str, form: dict):
        if fn in self.fail:
            return {"exception": "moodle_exception", "errorcode": "unavailable",
                    "message": self.fail[fn]}
        W = self.world
        if fn == "core_webservice_get_site_info":
            return {"userid": 5, "fullname": USER, "sitename": "Mock Moodle"}
        if fn == "core_enrol_get_users_courses":
            return W["courses"]
        if fn == "core_calendar_get_action_events_by_timesort":
            return {"events": W["events"]}
        if fn == "mod_assign_get_assignments":
            return {"courses": [{"id": 42, "assignments": W["assign"]}]}
        if fn == "mod_assign_get_submission_status":
            return {"lastattempt": {"submission": {"status": "new"}}}
        if fn == "mod_forum_get_forums_by_courses":
            return [{"id": 3, "course": 42, "name": "Announcements", "type": "news"}]
        if fn == "mod_forum_get_forum_discussions":
            return {"discussions": W["disc"]}
        if fn == "message_popup_get_popup_notifications":
            return {"notifications": W["notif"]}
        if fn == "gradereport_user_get_grade_items":
            return {"usergrades": [{"gradeitems": W["grades"]}]}
        if fn == "core_course_get_contents":
            return [{"modules": [{"id": 200, "name": MODULE, "modname": "resource",
                                  "url": "http://x/m", "contents": [{"timemodified": self.now}]}]}]
        if fn == "core_calendar_get_calendar_events":
            return {"events": W["cal"]}
        return {"exception": "x", "errorcode": "unknownfunction", "message": fn}

    def add_news(self):
        """Things that should produce alerts on the next run."""
        W = self.world
        W["disc"].append({"discussion": 9, "subject": DISCUSSION, "userfullname": "Lecturer",
                          "message": f"<p>{DISCUSSION_BODY}</p>"})
        W["notif"].append({"id": 4, "subject": NOTIFICATION, "read": False, "contexturl": "http://x/n"})
        W["grades"][0].update(graderaw=97.31, gradeformatted=GRADE)
        W["assign"][0]["duedate"] = self.now + 2 * 86400  # due date moved
