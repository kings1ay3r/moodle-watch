#!/usr/bin/env python3
"""Moodle -> chat watcher.

Polls Moodle's web-service API with a mobile-app token, compares the result with
the previous run's saved state, and posts alerts plus a daily digest to a chat
incoming webhook (Slack, Mattermost or Discord). Standard library only.

Environment:
  MOODLE_TOKEN      Moodle mobile-app web-service token (required)
  CHAT_WEBHOOK_URL  incoming-webhook URL (required unless --dry-run)
  CHAT_FLAVOR       slack | mattermost | discord   (default: slack)
  MOODLE_URL        default https://moodle.vilniustech.lt
  WATCH_TZ          default Europe/Vilnius
  DIGEST_HOUR       local hour after which the daily digest is sent (default 8)
  ALERT_HOURS       "deadline soon" threshold in hours (default 48)
  CLASS_LEAD_MIN    minutes before a class to send its reminder (default 30)
  CLASS_WAIT_MAX_MIN  longest a run will wait to send a reminder on time (default 40)
  CLASS_ICAL_URL    optional extra timetable feed (.ics) for classes Moodle doesn't list
  MOODLE_TOKEN_ISSUED / MOODLE_TOKEN_EXPIRES / TOKEN_LIFETIME_DAYS (84) / TOKEN_WARN_DAYS (5)
                    early warning before the token expires (set by get_token.py)
  DOWN_ALERT_AFTER (2) / DOWN_REMIND_HOURS (6) / SECTION_ALERT_AFTER (3)
                    "can't reach Moodle" and "can't read a section" alerts
  MOODLE_TIMEOUT (40) / MOODLE_RETRIES (3)   per-request timeout in seconds; attempts
  SLACK_BOT_TOKEN   optional (Slack only): bot token with chat:write. With
  SLACK_CHANNEL_ID  the channel id, class reminders and the daily digest are
                    booked with Slack's chat.scheduleMessage, so they arrive on
                    the minute even when GitHub delays or skips scheduled runs.

Privacy: run logs show counts only, and the state file keeps ids, timestamps
and hashes only (no grades, titles or course names). Repos can be public.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo

def env(name: str, default: str = "") -> str:
    """Read a setting. GitHub passes an unset repo variable as an empty string,
    so empty counts as unset (os.environ.get(name, default) would return "")."""
    value = (os.environ.get(name) or "").strip()
    return value or default


SITE = env("MOODLE_URL", "https://moodle.vilniustech.lt").rstrip("/")
TZ = ZoneInfo(env("WATCH_TZ", "Europe/Vilnius"))
DIGEST_HOUR = int(env("DIGEST_HOUR", "8"))
ALERT_HOURS = int(env("ALERT_HOURS", "48"))
CLASS_LEAD = int(env("CLASS_LEAD_MIN", "30")) * 60
CLASS_WAIT_MAX = int(env("CLASS_WAIT_MAX_MIN", "40")) * 60
# Token expiry estimate: Moodle's API doesn't reveal a token's own expiry date.
TOKEN_ISSUED = env("MOODLE_TOKEN_ISSUED")            # YYYY-MM-DD, set by get_token.py
TOKEN_EXPIRES = env("MOODLE_TOKEN_EXPIRES")          # YYYY-MM-DD, if you know the real date
TOKEN_LIFETIME_DAYS = int(env("TOKEN_LIFETIME_DAYS", "84"))  # Moodle default: 12 weeks
TOKEN_WARN_DAYS = int(env("TOKEN_WARN_DAYS", "5"))
# "Can't reach Moodle": alert after this many failed runs in a row, then every N hours.
DOWN_ALERT_AFTER = int(env("DOWN_ALERT_AFTER", "2"))
DOWN_REMIND_HOURS = int(env("DOWN_REMIND_HOURS", "6"))
SECTION_ALERT_AFTER = int(env("SECTION_ALERT_AFTER", "3"))  # one section failing N runs in a row
# Calendar events from these activity types are class sessions, not deadlines.
CLASS_MODULES = {"attendance", "bigbluebuttonbn", "zoom", "msteams", "teams",
                 "webex", "googlemeet", "jitsi"}
DAY = 86400

# The token can act as you (submit, post, message). This allowlist makes sure
# the watcher itself can only ever call read functions.
READ_ONLY_FUNCTIONS = {
    "core_webservice_get_site_info",
    "core_enrol_get_users_courses",
    "core_calendar_get_action_events_by_timesort",
    "mod_assign_get_assignments",
    "mod_assign_get_submission_status",
    "mod_forum_get_forums_by_courses",
    "mod_forum_get_forum_discussions",
    "message_popup_get_popup_notifications",
    "gradereport_user_get_grade_items",
    "core_course_get_contents",
    "core_calendar_get_calendar_events",
}


# Key for state hashes, set from MOODLE_TOKEN in main(). In a public repo, pull-request
# workflows from forks can read the Actions cache. Grades have few possible values,
# so a plain hash could be reversed by trying them all; a keyed hash can't without
# the token, which pull requests never get.
HASH_KEY = b""


def h(value) -> str:
    """Short one-way (keyed) hash, so the state file never holds grades or titles."""
    data = str(value).encode()
    if HASH_KEY:
        return hmac.new(HASH_KEY, data, hashlib.sha256).hexdigest()[:16]
    return hashlib.sha256(data).hexdigest()[:16]


def is_hash(v) -> bool:
    return isinstance(v, str) and len(v) == 16 and all(ch in "0123456789abcdef" for ch in v)


class TokenInvalid(Exception):
    pass


class MoodleError(Exception):
    """A Moodle call failed. `reason` is short and safe to log (no URLs, no data)."""

    def __init__(self, message: str, reason: str = "error"):
        super().__init__(message)
        self.reason = reason


class MoodleUnreachable(MoodleError):
    """Moodle couldn't be reached at all: network, timeout, HTTP error, maintenance."""


class ChatError(Exception):
    """Posting to the chat webhook failed."""


# ----------------------------------------------------------------- Moodle API
def flatten(value, prefix=""):
    """Turn nested params into Moodle's REST form: courseids[0]=1&options[a]=b."""
    if isinstance(value, dict):
        out = []
        for k, v in value.items():
            out += flatten(v, f"{prefix}[{k}]" if prefix else str(k))
        return out
    if isinstance(value, (list, tuple)):
        out = []
        for i, v in enumerate(value):
            out += flatten(v, f"{prefix}[{i}]")
        return out
    if isinstance(value, bool):
        return [(prefix, "1" if value else "0")]
    return [(prefix, str(value))]


class Moodle:
    def __init__(self, site: str, token: str, timeout: float = 40, retries: int = 3,
                 retry_delay: float = 3):
        self.site = site
        self.token = token
        self.timeout, self.retries, self.retry_delay = timeout, max(1, retries), retry_delay

    def _post(self, url: str, data: bytes, headers: dict, retries: int | None = None,
              timeout: float | None = None):
        """POST and parse JSON, retrying network trouble. Raises MoodleUnreachable."""
        req = urllib.request.Request(url, data=data, headers={"User-Agent": "moodle-watcher/1.0", **headers})
        retries = retries or self.retries
        for attempt in range(retries):
            try:
                with urllib.request.urlopen(req, timeout=timeout or self.timeout) as r:
                    raw = r.read()
                break
            except urllib.error.HTTPError as e:  # 5xx/4xx: e.g. 503 during maintenance
                body = e.read()[:4000].decode("utf-8", "replace").lower()
                e.close()
                reason = "maintenance page" if "maintenance" in body else f"HTTP {e.code}"
                if attempt == retries - 1:
                    raise MoodleUnreachable(reason, reason) from None
            except (TimeoutError, OSError) as e:  # URLError, resets, DNS, socket timeout
                text = str(getattr(e, "reason", e)).lower()
                reason = "timeout" if isinstance(e, TimeoutError) or "timed out" in text else "network error"
                if attempt == retries - 1:
                    raise MoodleUnreachable(reason, reason) from None
            time.sleep(self.retry_delay * (attempt + 1))
        try:
            return json.loads(raw)
        except ValueError:  # an HTML page instead of JSON, typically maintenance
            text = raw[:4000].decode("utf-8", "replace").lower()
            reason = "maintenance page" if "maintenance" in text else "unexpected response (not JSON)"
            raise MoodleUnreachable(reason, reason) from None

    def public_config(self) -> dict:
        """tool_mobile_get_public_config: needs no token; tells us about maintenance."""
        res = self._post(f"{self.site}/lib/ajax/service-nologin.php?info=tool_mobile_get_public_config",
                         json.dumps([{"index": 0, "methodname": "tool_mobile_get_public_config",
                                      "args": {}}]).encode(),
                         {"Content-Type": "application/json"}, retries=1, timeout=min(self.timeout, 20))
        return res[0]["data"] if isinstance(res, list) and not res[0].get("error") else {}

    def call(self, fn: str, **params):
        if fn not in READ_ONLY_FUNCTIONS:
            raise ValueError(f"{fn} is not on the read-only allowlist")
        fields = [("wstoken", self.token), ("wsfunction", fn),
                  ("moodlewsrestformat", "json")] + flatten(params)
        try:
            body = self._post(f"{self.site}/webservice/rest/server.php",
                              urllib.parse.urlencode(fields).encode(), {})
        except MoodleUnreachable as e:
            raise MoodleUnreachable(f"{fn}: {e}", e.reason) from None
        if isinstance(body, dict) and "exception" in body:
            code = body.get("errorcode", "") or "error"
            if code in ("invalidtoken", "invalidtimedtoken"):
                raise TokenInvalid(body.get("message", code))
            if code == "sitemaintenance":
                raise MoodleUnreachable(f"{fn}: site maintenance", "maintenance mode")
            raise MoodleError(f"{fn}: {code} {body.get('message', '')}".strip(), code)
        return body


# ------------------------------------------------------------------ collect
def strip_html(s: str | None, limit: int = 200) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", s or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def course_label(c: dict | None) -> str:
    """'Artificial Intelligence System Engineering (FMF)' -> without the '(FMF)'.
    VILNIUS TECH short names are codes like 'FMITM24103, A. B. Surname (T/P), EN'."""
    c = c or {}
    name = c.get("fullname") or c.get("shortname") or ""
    return re.sub(r"\s*\([^)]*\)\s*$", "", name) or name


def collect(m: Moodle, now: int) -> dict:
    """Read everything the watcher cares about into one plain dict."""
    info = m.call("core_webservice_get_site_info")  # raises TokenInvalid early
    uid = info["userid"]
    data = {"user": info.get("fullname", ""), "courses": {}, "events": [],
            "assignments": {}, "discussions": {}, "notifications": {},
            "grades": {}, "modules": {}, "classes": [], "errors": [],
            "error_sections": []}

    def guarded(label, fn):
        try:
            fn()
        except TokenInvalid:
            raise
        except Exception as e:  # one broken section must not kill the run
            data["errors"].append(f"{label}: {e}")   # goes to your chat only
            data["error_sections"].append(label)     # goes to the run log

    def courses():
        for c in m.call("core_enrol_get_users_courses", userid=uid):
            ended = c.get("enddate") and c["enddate"] < now - 120 * DAY
            if c.get("hidden") or ended:
                continue
            data["courses"][str(c["id"])] = course_label(c)
    guarded("courses", courses)
    cids = [int(c) for c in data["courses"]]
    cname = lambda cid: data["courses"].get(str(cid), f"course {cid}")

    def events():
        res = m.call("core_calendar_get_action_events_by_timesort",
                     timesortfrom=now - 30 * DAY, timesortto=now + 90 * DAY,
                     limitnum=50)
        for e in res.get("events", []):
            if e.get("modulename") in CLASS_MODULES:
                continue  # class sessions are handled by classes()
            data["events"].append({
                "id": e["id"], "name": e.get("name", ""),
                "due": e.get("timesort") or e.get("timestart"),
                "course": course_label(e.get("course")),
                "url": e.get("url") or (e.get("action") or {}).get("url", ""),
            })
    guarded("deadlines", events)

    def assignments():
        if not cids:
            return
        res = m.call("mod_assign_get_assignments", courseids=cids)
        for c in res.get("courses", []):
            for a in c.get("assignments", []):
                rec = {"name": a["name"], "course": cname(c["id"]),
                       "due": a.get("duedate") or 0,
                       "url": f"{SITE}/mod/assign/view.php?id={a['cmid']}",
                       "status": None, "grade": None}
                if rec["due"] and now - 30 * DAY < rec["due"] < now + 90 * DAY:
                    try:
                        st = m.call("mod_assign_get_submission_status", assignid=a["id"])
                        last = st.get("lastattempt") or {}
                        sub = last.get("submission") or last.get("teamsubmission") or {}
                        rec["status"] = sub.get("status")
                        rec["grade"] = strip_html((st.get("feedback") or {}).get("gradefordisplay"), 60) or None
                    except MoodleError:
                        pass
                data["assignments"][str(a["id"])] = rec
    guarded("assignments", assignments)

    def forums():
        if not cids:
            return
        for f in m.call("mod_forum_get_forums_by_courses", courseids=cids):
            res = m.call("mod_forum_get_forum_discussions", forumid=f["id"],
                         page=0, perpage=10)
            for d in res.get("discussions", []):
                did = d.get("discussion") or d["id"]
                data["discussions"][str(did)] = {
                    "subject": d.get("subject") or d.get("name", ""),
                    "author": d.get("userfullname", ""),
                    "course": cname(f["course"]), "forum": f.get("name", ""),
                    "news": f.get("type") == "news",
                    "preview": strip_html(d.get("message")),
                    "url": f"{SITE}/mod/forum/discuss.php?d={did}",
                }
    guarded("forums", forums)

    def notifications():
        res = m.call("message_popup_get_popup_notifications", useridto=uid,
                     newestfirst=1, limit=25, offset=0)
        for n in res.get("notifications", []):
            data["notifications"][str(n["id"])] = {
                "subject": strip_html(n.get("subject"), 150),
                "url": n.get("contexturl") or "", "read": bool(n.get("read")),
            }
    guarded("notifications", notifications)

    def grades():
        for cid in cids:
            res = m.call("gradereport_user_get_grade_items", courseid=cid, userid=uid)
            for ug in res.get("usergrades", []):
                for g in ug.get("gradeitems", []):
                    if g.get("itemtype") == "course" or g.get("graderaw") is None:
                        continue
                    data["grades"][f"{cid}:{g['id']}"] = {
                        "item": g.get("itemname") or "Grade item",
                        "course": cname(cid),
                        "grade": strip_html(g.get("gradeformatted"), 40) or str(g["graderaw"]),
                    }
    guarded("grades", grades)

    def contents():
        for cid in cids:
            for sec in m.call("core_course_get_contents", courseid=cid):
                for mod in sec.get("modules", []):
                    if mod.get("modname") == "label" or not mod.get("uservisible", True):
                        continue
                    files = mod.get("contents") or []
                    data["modules"][str(mod["id"])] = {
                        "name": mod.get("name", ""), "type": mod.get("modname", ""),
                        "course": cname(cid), "url": mod.get("url", ""),
                        "modified": max((f.get("timemodified") or 0 for f in files), default=0),
                    }
    guarded("course contents", contents)

    # Classes from today 00:00 local to the end of tomorrow.
    day0 = int(datetime.fromtimestamp(now, TZ).replace(hour=0, minute=0, second=0,
                                                         microsecond=0).timestamp())
    def add_class(key, title, course, start, end, location="", url=""):
        if day0 <= start < day0 + 2 * DAY:
            data["classes"].append({"key": h(key), "title": title, "course": course,
                                    "start": start, "end": end or start,
                                    "location": location, "url": url})

    def moodle_classes():
        if not cids:
            return
        res = m.call("core_calendar_get_calendar_events",
                     events={"courseids": cids},
                     options={"timestart": day0, "timeend": day0 + 2 * DAY,
                              "userevents": False, "siteevents": False})
        for e in res.get("events", []):
            mod, dur = e.get("modulename") or "", e.get("timeduration") or 0
            lecture = not mod and e.get("eventtype") in ("course", "group") and dur > 0
            if mod in CLASS_MODULES or lecture:
                start = e["timestart"]
                add_class(f"m{e['id']}:{start}", e.get("name", "Class"),
                          cname(e.get("courseid")), start, start + dur,
                          strip_html(e.get("location"), 80),
                          f"{SITE}/calendar/view.php?view=day&time={start}")
    guarded("classes", moodle_classes)

    def feed_classes():
        url = env("CLASS_ICAL_URL")
        if not url:
            return
        req = urllib.request.Request(url, headers={"User-Agent": "moodle-watcher/1.0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            text = r.read().decode("utf-8", "replace")
        taken = {c["start"] for c in data["classes"]}  # Moodle already has it
        for ev in parse_ics(text):
            if ev["start"] not in taken:
                add_class(f"i{ev.get('uid') or ev.get('summary', '')}:{ev['start']}",
                          ev.get("summary", "Class"), "", ev["start"], ev.get("end"),
                          ev.get("location", ""), ev.get("url", ""))
    guarded("timetable feed", feed_classes)
    data["classes"].sort(key=lambda c: c["start"])
    return data


def ics_time(value: str, tzid: str | None) -> int | None:
    if len(value) == 8:
        return None  # all-day entry, not a class slot
    try:
        if value.endswith("Z"):
            dt = datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        else:
            try:
                zone = ZoneInfo(tzid) if tzid else TZ
            except Exception:
                zone = TZ  # e.g. Windows zone names: assume local time
            dt = datetime.strptime(value[:15], "%Y%m%dT%H%M%S").replace(tzinfo=zone)
    except ValueError:
        return None
    return int(dt.timestamp())


def parse_ics(text: str) -> list[dict]:
    """Minimal iCalendar reader: VEVENT start/end/summary/location/uid/url."""
    text = re.sub(r"\r?\n[ \t]", "", text)  # unfold continuation lines
    events, cur = [], None
    for line in text.splitlines():
        if line.strip() == "BEGIN:VEVENT":
            cur = {}
        elif line.strip() == "END:VEVENT":
            if cur and cur.get("start"):
                events.append(cur)
            cur = None
        elif cur is not None and ":" in line:
            head, value = line.split(":", 1)
            name, *params = head.split(";")
            name = name.upper()
            opts = {k.upper(): v for k, v in (x.split("=", 1) for x in params if "=" in x)}
            if name in ("DTSTART", "DTEND"):
                cur["start" if name == "DTSTART" else "end"] = ics_time(value.strip(), opts.get("TZID"))
            elif name in ("SUMMARY", "LOCATION", "UID", "URL"):
                cur[name.lower()] = (value.strip().replace("\\n", " ").replace("\\,", ",")
                                     .replace("\\;", ";").replace("\\\\", "\\"))
    return events


# --------------------------------------------------------------------- diff
def diff(state: dict, data: dict, now: int) -> tuple[list[dict], dict]:
    """Compare a fresh collect() with saved state. Returns (alerts, new_state)."""
    first = not state.get("initialised")
    new = dict(state)
    alerts: list[dict] = []

    def add(kind, **kw):
        if not first:
            alerts.append({"kind": kind, **kw})

    # New forum posts / announcements
    seen = set(state.get("discussions", []))
    for did, d in data["discussions"].items():
        if did not in seen:
            add("discussion", **d)
    new["discussions"] = sorted(seen | set(data["discussions"]))

    # New bell notifications (keep the newest 500 ids)
    seen = state.get("notifications", [])
    for nid, n in data["notifications"].items():
        if nid not in seen and not n["read"]:
            add("notification", **n)
    new["notifications"] = (list(data["notifications"]) +
                            [x for x in seen if x not in data["notifications"]])[:500]

    # Grades released or changed. If the hash key changed (new token, or state from
    # before keyed hashes), old hashes can't be compared: re-baseline quietly and
    # alert only for grade items never seen before.
    key_id = h("state-key-id")
    rebase = state.get("key_id") != key_id
    raw = state.get("grades", {})
    old = {} if rebase else {k: v if is_hash(v) else h(v) for k, v in raw.items()}
    for key, g in data["grades"].items():
        if (key not in raw) if rebase else (old.get(key) != h(g["grade"])):
            add("grade", changed=key in old, **g)
    new["grades"] = {**old, **{k: h(g["grade"]) for k, g in data["grades"].items()}}
    new["key_id"] = key_id

    # New or updated course materials
    old = state.get("modules", {})
    for mid, mod in data["modules"].items():
        if mid not in old:
            add("material", updated=False, **mod)
        elif mod["modified"] > old[mid]:
            add("material", updated=True, **mod)
    new["modules"] = {**old, **{k: m["modified"] for k, m in data["modules"].items()}}

    # Assignment due dates moved, and submission status
    old = state.get("due", {})
    for aid, a in data["assignments"].items():
        if aid in old and a["due"] and old[aid] != a["due"]:
            add("due_changed", old=old[aid], **a)
    new["due"] = {**old, **{k: a["due"] for k, a in data["assignments"].items()}}

    # Deadline soon (once per event+due time). Action events vanish once submitted.
    alerted = set(state.get("alerted", []))
    for e in data["events"]:
        key = f"{e['id']}:{e['due']}"
        if e["due"] and now < e["due"] <= now + ALERT_HOURS * 3600 and key not in alerted:
            add("deadline_soon", **e)
            alerted.add(key)
    new["alerted"] = sorted(alerted)[-500:]

    new["initialised"] = True
    return alerts, new


# --------------------------------------------------------------------- chat
class Chat:
    LIMITS = {"slack": 3500, "mattermost": 3500, "discord": 1900}

    def __init__(self, url: str | None, flavor: str, dry_run: bool):
        if flavor not in self.LIMITS:
            raise SystemExit(f"CHAT_FLAVOR must be one of {sorted(self.LIMITS)}")
        self.url, self.flavor, self.dry_run = url, flavor, dry_run

    def esc(self, s: str) -> str:
        if self.flavor == "slack":
            return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        return s

    def bold(self, s: str) -> str:
        return f"*{self.esc(s)}*" if self.flavor == "slack" else f"**{s}**"

    def link(self, text: str, url: str) -> str:
        if not url:
            return self.esc(text)
        if self.flavor == "slack":
            return f"<{url}|{self.esc(text).replace('|', '¦')}>"
        return f"[{text.replace(']', ')')}]({url})"

    def send(self, text: str) -> None:
        for chunk in self._chunks(text):
            if self.dry_run:
                print(chunk + "\n" + "-" * 60)
                continue
            key = "content" if self.flavor == "discord" else "text"
            req = urllib.request.Request(
                self.url, data=json.dumps({key: chunk}).encode(),
                headers={"Content-Type": "application/json",
                         "User-Agent": "moodle-watcher/1.0"})
            try:
                with urllib.request.urlopen(req, timeout=30):
                    pass
            except urllib.error.HTTPError as e:
                raise ChatError(f"HTTP {e.code}") from None
            except (TimeoutError, OSError) as e:
                raise ChatError(type(e).__name__) from None

    def _chunks(self, text: str):
        limit, buf = self.LIMITS[self.flavor], ""
        for line in text.splitlines():
            if len(buf) + len(line) + 1 > limit and buf:
                yield buf
                buf = ""
            buf += line[:limit] + "\n"
        if buf.strip():
            yield buf


# ------------------------------------------------------------------- render
def when(ts: int, now: int) -> str:
    local = datetime.fromtimestamp(ts, TZ).strftime("%a %d %b %H:%M")
    delta = ts - now
    span = abs(delta)
    rel = f"{span // DAY}d {span % DAY // 3600}h" if span >= DAY else f"{span // 3600}h {span % 3600 // 60}m"
    return f"{local} ({'in ' + rel if delta >= 0 else rel + ' overdue'})"


def render_alerts(chat: Chat, alerts: list[dict], now: int) -> str:
    b, L = chat.bold, chat.link
    order = ["deadline_soon", "due_changed", "grade", "discussion", "notification", "material"]
    lines = [b("🎓 Moodle updates")]
    for a in sorted(alerts, key=lambda a: order.index(a["kind"])):
        k, course = a["kind"], chat.esc(f"[{a.get('course', '')}]")
        if k == "deadline_soon":
            lines.append(f"⏰ {course} {L(a['name'], a['url'])} is due {when(a['due'], now)}, still open")
        elif k == "due_changed":
            lines.append(f"📅 {course} {L(a['name'], a['url'])}: due date moved from "
                         f"{when(a['old'], now)} to {when(a['due'], now)}")
        elif k == "grade":
            verb = "changed to" if a["changed"] else "graded:"
            lines.append(f"🏅 {course} {chat.esc(a['item'])} {verb} {b(a['grade'])}")
        elif k == "discussion":
            icon = "📢" if a["news"] else "💬"
            lines.append(f"{icon} {course} {L(a['subject'], a['url'])} by {chat.esc(a['author'])}"
                         + (f"\n    {chat.esc(a['preview'])}" if a["preview"] else ""))
        elif k == "notification":
            lines.append(f"🔔 {L(a['subject'], a['url'])}")
        elif k == "material":
            verb = "updated" if a["updated"] else "new"
            lines.append(f"📄 {course} {verb} {chat.esc(a['type'])}: {L(a['name'], a['url'])}")
    return "\n".join(lines)


def hm(ts: int) -> str:
    return datetime.fromtimestamp(ts, TZ).strftime("%H:%M")


def class_line(chat: Chat, c: dict) -> str:
    course = chat.esc(f"[{c['course']}] ") if c["course"] else ""
    where = f" · {chat.esc(c['location'])}" if c["location"] else ""
    return f"{hm(c['start'])}–{hm(c['end'])} {course}{chat.link(c['title'], c['url'])}{where}"


def render_class_reminder(chat: Chat, c: dict, now: int) -> str:
    mins = max(0, round((c["start"] - now) / 60))
    return f"{chat.bold(f'📚 Class in {mins} min')}\n{class_line(chat, c)}"


def render_digest(chat: Chat, data: dict, now: int, expiry: str = "") -> str:
    b, L = chat.bold, chat.link
    today = datetime.fromtimestamp(now, TZ).strftime("%A %d %B")
    today_date = datetime.fromtimestamp(now, TZ).date()
    todays = [c for c in data["classes"]
              if datetime.fromtimestamp(c["start"], TZ).date() == today_date]
    events = sorted((e for e in data["events"] if e["due"]), key=lambda e: e["due"])
    overdue = [e for e in events if e["due"] < now]
    week = [e for e in events if now <= e["due"] <= now + 7 * DAY]
    later = [e for e in events if e["due"] > now + 7 * DAY]
    fmt = lambda e: f"• {chat.esc('[' + e['course'] + ']')} {L(e['name'], e['url'])}: {when(e['due'], now)}"

    lines = [b(f"☀️ Moodle digest for {today}")]
    lines += ["", b(f"📚 Classes today ({len(todays)})")] + (
        [f"• {class_line(chat, c)}" for c in todays] or ["• no classes today"])
    if overdue:
        lines += ["", b(f"Overdue, not submitted ({len(overdue)})")] + [fmt(e) for e in overdue]
    lines += ["", b(f"Due in the next 7 days ({len(week)})")] + ([fmt(e) for e in week] or ["• nothing 🎉"])
    if later:
        lines += ["", f"…and {len(later)} more later. Next: " + fmt(later[0])[2:]]
    unread = [n for n in data["notifications"].values() if not n["read"]]
    if unread:
        lines += ["", f"🔔 {len(unread)} unread Moodle notification(s)"]
    if expiry:
        lines += ["", expiry]
    if data["errors"]:
        lines += ["", "⚠️ Couldn't read: " + chat.esc("; ".join(data["errors"]))[:500]]
    return "\n".join(lines)


def token_days_left(today):
    """(days until the token expires, estimated?) or (None, False) if unknown."""
    try:
        if TOKEN_EXPIRES:
            return (date.fromisoformat(TOKEN_EXPIRES) - today).days, False
        if TOKEN_ISSUED:
            end = date.fromisoformat(TOKEN_ISSUED) + timedelta(days=TOKEN_LIFETIME_DAYS)
            return (end - today).days, True
    except ValueError:
        print("MOODLE_TOKEN_ISSUED/EXPIRES is not a YYYY-MM-DD date: no expiry warning")
    return None, False


def expiry_line(chat: Chat, days: int, estimated: bool) -> str:
    est = " (estimated)" if estimated else ""
    if days <= 0:
        head = f"🔑 Moodle token is past its{' estimated' if estimated else ''} expiry date"
        tail = "It still works today but may stop any time."
    else:
        head = f"🔑 Moodle token expires in ~{days} day{'s' if days != 1 else ''}{est}"
        tail = "Renew it before it stops:"
    return (chat.bold(head) + f"\n{tail} `python3 get_token.py --repo <owner/repo>`")


def token_message(chat: Chat) -> str:
    return (chat.bold("🔑 Moodle token expired or revoked") + "\n"
            "The watcher can't read Moodle until you renew it. On your computer run:\n"
            "`python3 get_token.py --repo <owner/repo>`\n"
            "and sign in when the browser opens. It takes about a minute.")


# --------------------------------------------------------------------- main
def load_state(path: str) -> dict:
    try:
        with open(path) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_state(path: str, state: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=1, sort_keys=True)
    os.replace(tmp, path)


class SlackScheduler:
    """Books messages at an exact time with chat.scheduleMessage (needs a bot
    token with chat:write, and the bot invited to the channel)."""

    def __init__(self, token: str, channel: str):
        self.token, self.channel = token, channel

    def api(self, method: str, payload: dict) -> dict:
        req = urllib.request.Request(
            f"https://slack.com/api/{method}",
            data=json.dumps({"channel": self.channel, **payload}).encode(),
            headers={"Content-Type": "application/json; charset=utf-8",
                     "Authorization": f"Bearer {self.token}",
                     "User-Agent": "moodle-watcher/1.0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            res = json.load(r)
        if not res.get("ok"):
            raise RuntimeError(res.get("error", "unknown_error"))
        return res

    def schedule(self, text: str, post_at: int) -> str:
        return self.api("chat.scheduleMessage", {"text": text, "post_at": post_at})["scheduled_message_id"]

    def cancel(self, msg_id: str) -> None:
        self.api("chat.deleteScheduledMessage", {"scheduled_message_id": msg_id})


def book_classes(chat: Chat, sched: SlackScheduler, state: dict, classes: list[dict],
                 now: int) -> int:
    """Book each class's reminder in Slack as soon as the class comes into view.
    A class whose time changes gets a new key, so its old booking is cancelled."""
    booked = state.setdefault("booked", {})  # class key -> {"id": ..., "at": post_at}
    current = {c["key"] for c in classes}
    for key, b in list(booked.items()):
        if b["at"] <= now:
            del booked[key]  # already posted by Slack
        elif key not in current:
            try:
                sched.cancel(b["id"])
            except Exception as e:
                print(f"slack: couldn't cancel a booking ({e})")
            del booked[key]
    made = 0
    for c in classes:
        post_at = c["start"] - CLASS_LEAD
        if c["key"] in booked or c["key"] in state.get("reminded", []) or post_at < now + 120:
            continue  # too close to book: the wait loop sends it
        try:
            booked[c["key"]] = {"id": sched.schedule(render_class_reminder(chat, c, post_at), post_at),
                                "at": post_at}
            made += 1
        except Exception as e:  # e.g. not_in_channel: fall back to the wait loop
            print(f"slack: booking failed ({e}); using the wait loop")
            break
    return made


def next_digest_slot(now: int, skip_day: str | None = None) -> int:
    """Timestamp of the next DIGEST_HOUR:00 local time at least 2 min away
    (Slack refuses bookings in the past), skipping the day skip_day."""
    day = datetime.fromtimestamp(now, TZ).date()
    for _ in range(3):
        at = int(datetime.combine(day, dtime(DIGEST_HOUR), tzinfo=TZ).timestamp())
        if at >= now + 120 and day.isoformat() != skip_day:
            return at
        day += timedelta(days=1)
    return at


def book_digest(chat: Chat, sched: SlackScheduler, state: dict, data: dict, now: int) -> bool:
    """Book the next daily digest at exactly DIGEST_HOUR:00 with Slack, so it
    doesn't depend on when GitHub gets round to a scheduled run (it often
    skips them for hours). Each run re-books it with fresh content. Returns
    True if a digest booking is in place."""
    b = state.get("digest_booking")
    at = next_digest_slot(now, skip_day=state.get("last_digest"))
    day = datetime.fromtimestamp(at, TZ).date().isoformat()
    if b and b["day"] == day and b["at"] == at and b["at"] - now < 300:
        return True  # too close to touch safely: let Slack post it
    if b:
        try:
            sched.cancel(b["id"])
        except Exception as e:
            print(f"slack: couldn't cancel the digest booking ({e})")
        state.pop("digest_booking", None)
    try:
        msg_id = sched.schedule(render_digest(chat, data, at), at)
    except Exception as e:  # fall back to sending from a run after DIGEST_HOUR
        print(f"slack: digest booking failed ({e}); sending from the next run instead")
        return False
    state["digest_booking"] = {"id": msg_id, "at": at, "day": day}
    return True


def remind_classes(chat: Chat, state: dict, classes: list[dict], state_path: str,
                   clock=time.time, sleep=time.sleep) -> int:
    """Send each class's reminder CLASS_LEAD before it starts. GitHub's cron starts
    runs 5-15 min late, so a run waits (up to CLASS_WAIT_MAX) for the exact moment
    rather than hoping the next run lands on time. Classes already booked in
    Slack are skipped."""
    sent = 0
    for c in sorted(classes, key=lambda c: c["start"]):
        t = int(clock())
        if (c["key"] in state.get("reminded", []) or c["key"] in state.get("booked", {})
                or c["start"] <= t):
            continue
        target = c["start"] - CLASS_LEAD
        if target - t > CLASS_WAIT_MAX:
            continue  # a later run will handle it
        if target > t:
            print(f"waiting {target - t}s for 1 class reminder")
            sys.stdout.flush()
            sleep(target - t)
        chat.send(render_class_reminder(chat, c, int(clock())))
        state["reminded"] = (state.get("reminded", []) + [c["key"]])[-300:]
        save_state(state_path, state)
        sent += 1
    return sent


def duration(sec: int) -> str:
    if sec < 3600:
        return f"~{max(1, round(sec / 60))} min"
    hours = round(sec / 3600, 1)
    return f"~{hours:g} h"


def since_text(ts: int, now: int) -> str:
    same_day = datetime.fromtimestamp(ts, TZ).date() == datetime.fromtimestamp(now, TZ).date()
    return hm(ts) if same_day else datetime.fromtimestamp(ts, TZ).strftime("%a %H:%M")


def down_message(chat: Chat, down: dict, maintenance_note: str, now: int) -> str:
    maint = "maintenance" in down["reason"]
    head = "🛠️ Moodle is in maintenance" if maint else "⚠️ Can't reach Moodle"
    text = (f"{chat.bold(head + ' since ' + since_text(down['since'], now))} "
            f"({chat.esc(down['reason'])}, {down['count']} checks in a row).")
    if maintenance_note:
        text += "\n" + chat.esc(maintenance_note)
    return text + "\nNo updates until it's back. You'll get a message when it is."


def handle_down(m: Moodle, chat: Chat, state: dict, state_path: str, now: int,
                err: Exception) -> None:
    """Moodle couldn't be reached. Alert after DOWN_ALERT_AFTER failed runs in a row
    (so one blip stays quiet), then remind every DOWN_REMIND_HOURS."""
    down = state.get("down") or {"since": now, "count": 0, "last_alert": 0}
    down["count"] += 1
    down["reason"] = getattr(err, "reason", "") or type(err).__name__
    note = ""
    try:  # Moodle's public config says whether it's in maintenance (no token needed)
        cfg = m.public_config()
        if cfg.get("maintenanceenabled"):
            down["reason"] = "maintenance mode"
            note = strip_html(cfg.get("maintenancemessage"), 300)
    except Exception:
        pass
    state["down"] = down
    save_state(state_path, state)  # count the failure even if posting fails below
    due = down["count"] >= DOWN_ALERT_AFTER and (
        not down["last_alert"] or now - down["last_alert"] >= DOWN_REMIND_HOURS * 3600)
    if due:
        chat.send(down_message(chat, down, note, now))
        down["last_alert"] = now
        save_state(state_path, state)
    print(f"moodle unreachable ({down['reason']}): {down['count']} failed run(s) in a row, "
          f"alert {'sent' if due else 'not sent'}")


def section_streak_alerts(chat: Chat, state: dict, data: dict, now: int) -> str:
    """Alert once when the same section fails SECTION_ALERT_AFTER runs in a row."""
    old, new, lines = state.get("section_fail", {}), {}, []
    for label in data["error_sections"]:
        st = old.get(label) or {"since": now, "count": 0, "alerted": False}
        st["count"] += 1
        if st["count"] >= SECTION_ALERT_AFTER and not st["alerted"]:
            detail = next((e[len(label) + 2:] for e in data["errors"] if e.startswith(label + ":")), "")
            lines.append(f"⚠️ Couldn't read {chat.bold(label)} for {duration(now - st['since'])}"
                         + (f": {chat.esc(detail[:200])}" if detail else ""))
            st["alerted"] = True
        new[label] = st
    state["section_fail"] = new  # a section that works again drops out
    return "\n".join(lines)


def run(m: Moodle, chat: Chat, state_path: str, force_digest=False, now=None,
        clock=time.time, sleep=time.sleep, sched: SlackScheduler | None = None) -> int:
    now = int(now or time.time())
    state = load_state(state_path)
    today = datetime.fromtimestamp(now, TZ).date().isoformat()
    try:
        data = collect(m, now)
    except TokenInvalid:
        state.pop("down", None)  # Moodle answered, so it isn't down
        if state.get("token_alert") != today:
            chat.send(token_message(chat))
            state["token_alert"] = today
            save_state(state_path, state)
        print("Token invalid; alert sent once today.", file=sys.stderr)
        return 0
    except (MoodleError, OSError, ValueError) as e:
        handle_down(m, chat, state, state_path, now, e)
        return 0
    state.pop("token_alert", None)

    down = state.pop("down", None)
    if down and down.get("last_alert"):  # we told the user it was down: say it's back
        chat.send(f"{chat.bold('✅ Moodle reachable again')} (down {duration(now - down['since'])}).")

    first = not state.get("initialised")
    alerts, state = diff(state, data, now)
    if first:
        chat.send(chat.bold("✅ Moodle watcher connected") +
                  f" as {chat.esc(data['user'])}: watching {len(data['courses'])} course(s).")
    elif alerts:
        chat.send(render_alerts(chat, alerts, now))
    streak = section_streak_alerts(chat, state, data, now)
    if streak:
        chat.send(streak)

    # Early warning before the token expires: once a day, inside the digest if one goes out now.
    days, estimated = token_days_left(datetime.fromtimestamp(now, TZ).date())
    expiry = ""
    if days is not None and days <= TOKEN_WARN_DAYS and state.get("expiry_warn") != today:
        expiry = expiry_line(chat, days, estimated)
        state["expiry_warn"] = today

    # A digest Slack already posted at the booked time counts as today's digest.
    b = state.get("digest_booking")
    if b and b["at"] <= now:
        state["last_digest"] = max(state.get("last_digest") or "", b["day"])
        state.pop("digest_booking")

    local_hour = datetime.fromtimestamp(now, TZ).hour
    if force_digest or first or (local_hour >= DIGEST_HOUR and state.get("last_digest") != today):
        chat.send(render_digest(chat, data, now, expiry))
        state["last_digest"] = today
    elif expiry:
        chat.send(expiry)
    if sched:
        book_digest(chat, sched, state, data, now)

    booked = book_classes(chat, sched, state, data["classes"], now) if sched else 0
    save_state(state_path, state)
    reminders = remind_classes(chat, state, data["classes"], state_path, clock, sleep)
    # Counts only: on a public repo anyone can read the run log.
    print(f"ok: {len(alerts)} alert(s), {len(data['classes'])} class(es) in view, "
          f"{booked} booked, {reminders} reminder(s) sent, {len(data['errors'])} section error(s)")
    if data["error_sections"]:
        print("  sections that failed (details are in your chat digest):",
              ", ".join(data["error_sections"]), file=sys.stderr)
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--state", default="state.json", help="state file (default state.json)")
    p.add_argument("--dry-run", action="store_true", help="print messages instead of posting")
    p.add_argument("--digest", action="store_true", help="send the digest now")
    args = p.parse_args()

    token = env("MOODLE_TOKEN")
    url = env("CHAT_WEBHOOK_URL")
    # Not set up yet (e.g. a fresh copy of the template): skip quietly, don't fail.
    if not token:
        print("MOODLE_TOKEN is not set: skipping. See README → Setup.")
        return 0
    if not url and not args.dry_run:
        print("CHAT_WEBHOOK_URL is not set: skipping. See README → Setup.")
        return 0
    flavor = env("CHAT_FLAVOR", "slack").lower()
    global HASH_KEY
    HASH_KEY = hashlib.sha256(b"moodle-watcher-state:" + token.encode()).digest()
    chat = Chat(url, flavor, args.dry_run)
    sched = None
    bot, channel = env("SLACK_BOT_TOKEN"), env("SLACK_CHANNEL_ID")
    if flavor == "slack" and bot and channel and not args.dry_run:
        sched = SlackScheduler(bot, channel)
    moodle = Moodle(SITE, token, timeout=float(env("MOODLE_TIMEOUT", "40")),
                    retries=int(env("MOODLE_RETRIES", "3")))
    try:
        return run(moodle, chat, args.state, force_digest=args.digest, sched=sched)
    except ChatError as e:
        # Chat is how we tell you about problems. If it's broken, fail the run so
        # GitHub emails you instead.
        print(f"Couldn't post to chat ({e}). Failing this run so GitHub emails you; "
              "check CHAT_WEBHOOK_URL.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
