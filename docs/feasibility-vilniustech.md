# Feasibility study: VILNIUS TECH (worked example)

> Kept as an example of checking one university's Moodle. For your own Moodle, `get_token.py --url …` runs the key check (is the mobile app service on?) for you.

_Checked 2026-12-05 against https://moodle.vilniustech.lt (live probes, results below)._

## Verdict

**Feasible. No password, cookie or authenticator automation is needed.**
VILNIUS TECH Moodle has the **mobile web-service API** switched on. The official Moodle app uses it to
get a long-lived **API token** after a single ADFS sign-in in a browser. A cloud job can use that token
with Moodle's REST API until it expires, then ask the student in chat to redo the 1-minute sign-in.

## What the probes showed

| Check | Result | What it means |
|---|---|---|
| `tool_mobile_get_public_config` | `enablewebservices: 1`, `enablemobilewebservice: 1` | The REST API is available to students |
| Login type | `typeoflogin: 3` (embedded browser), IdP "VILNIUS TECH ADFS" | Tokens are issued through the SSO launch flow |
| `admin/tool/mobile/launch.php?service=moodle_mobile_app…` | 303 → `fs.vilniustech.lt/adfs/ls/` (SAML) | The token launch endpoint works and hands off to ADFS |
| `webservice/rest/server.php` with a fake token | `invalidtoken` error | The REST endpoint is live and expects a token |
| `tool_mfa_enabled` | `false` | MFA lives only in ADFS, so after the token is issued Moodle API calls need no MFA |
| Calendar → Export | "Calendar URL" option available | A secret iCal feed URL that needs no login at all (deadlines only) |
| User menu → Security keys | Page empty for the test student account | Students probably can't create tokens there; use the launch flow instead |

## The three questions, answered

### 1. Keep the login token active → use a Moodle API token, not a browser session
- **Don't** try to keep a browser session (`MoodleSession` cookie + ADFS cookie) alive on a server. It
  times out, it is tied to the browser, and renewing it means a full SAML sign-in again.
- **Do** get a mobile-app token once:
  1. In a browser where you're signed in to Moodle, open
     `https://moodle.vilniustech.lt/admin/tool/mobile/launch.php?service=moodle_mobile_app&passport=<random>&urlscheme=moodlemobile`
  2. Moodle redirects to `moodlemobile://token=<base64>`. The browser can't open that link, but Chrome
     shows the full URL in DevTools (Console: "Failed to launch 'moodlemobile://token=…'").
  3. Base64-decode it to `signature:::TOKEN:::privatetoken` and keep the middle part.
  4. Store `TOKEN` as a secret in the cloud job. A small setup script can do steps 2–3 for you.
- **Lifetime:** Moodle's default for these tokens is **12 weeks**, but the site admin can change it.
  The job treats an `invalidtoken` response as "expired" and posts a re-auth link to chat, so
  you'd re-auth about once a term.

### 2. Get the authenticator code automatically → not recommended, and not needed
- If your ADFS MFA is a TOTP app, the job would have to keep the TOTP seed on the server. That turns
  two-factor into one factor managed by a script, which goes around a control the university's IT runs
  and probably breaks their acceptable-use rules. If it's push approval (Microsoft Authenticator),
  there's no seed to get at all.
- **The token route avoids this entirely:** MFA happens once, in your browser, when the token is issued.

### 3. Regular updates in a chat app (Mattermost, Slack, Discord) → easy
- **Incoming webhook** (simplest): your Mattermost admin must allow incoming webhooks. You create one
  that posts to a private channel or DM, and the job sends JSON to it.
- **Bot account + token** if webhooks are off: the job posts with `POST /api/v4/posts` to a DM channel.

## Proposed design

```
cron (every 30 min)         Moodle REST API                      Mattermost
┌──────────────┐  token  ┌─────────────────────────────┐  diff  ┌──────────────┐
│ watcher.py   │────────▶│ calendar action events      │──────▶│ webhook /    │
│ (stateless + │         │ assignments + submission st.│       │ bot DM       │
│  state.json) │◀────────│ forum discussions (news)    │       └──────────────┘
└──────────────┘         │ popup notifications, grades │
                         │ course contents (new files) │
                         └─────────────────────────────┘
```

Moodle web-service functions it would call (all available to the mobile service):
- `core_webservice_get_site_info`: health check and userid
- `core_calendar_get_action_events_by_timesort`: upcoming and overdue deadlines
- `mod_assign_get_assignments` / `mod_assign_get_submission_status`: due dates, submitted or not, feedback
- `mod_forum_get_forum_discussions`: new announcements
- `message_popup_get_popup_notifications`: the bell notifications
- `gradereport_user_get_grade_items`: new grades
- `core_course_get_contents`: newly added lecture files (`timemodified`)

What gets posted:
- **Daily digest (08:00 Vilnius):** deadlines in the next 7 days, overdue items, new materials, new grades.
- **Immediate alerts:** new announcement, deadline under 48 h and not submitted, grade released, token expiring or expired.

## Hosting options

| Option | Cost | Pros | Cons |
|---|---|---|---|
| **GitHub Actions cron (private repo)** ← recommended | Free | Secrets store built in, zero servers, Python | Cron can start 5–15 min late. State goes in an Actions cache or a committed JSON file |
| Cloudflare Worker + Cron Trigger + KV | Free tier | Punctual, KV for state | Must be JS/TS, more setup |
| Small VPS / Fly.io / Railway | ~$0–5/mo | Full control, can also run an always-on bot | You patch and maintain it |
| Claude scheduled cloud task (`/schedule`) | Uses Claude usage | Can write an AI digest ("what to study today") | Costs tokens on every run. Better as an extra daily summary on top of a plain watcher |

## Risks and safeguards
- **The token is your whole account.** Anyone holding it can submit, post and send messages as you.
  Keep it only in encrypted secrets, use a private repo, never log it, and use only read functions in code.
- **Polling load:** every 30 min with about 10 calls is gentler than the Moodle app itself.
- **Policy:** this is the same API and token the official Moodle app uses, so it's ordinary use. If unsure,
  ask IT (pagalba@vilniustech.lt) whether reading your own data through the API is fine.
- **Token lifetime is unknown until issued.** It shows as "Valid until" on the Security keys page, or
  you find out from the first expiry. The re-auth alert covers it either way.
