# Moodle watcher

> **New here? → [Step-by-step setup guide](docs/SETUP.md)**: about 20 minutes, no coding needed.

Checks your Moodle every 30 minutes from GitHub Actions (free) and posts to Slack, Mattermost or Discord:

- **Instant alerts:** new announcements and forum posts, bell notifications, grades released or changed,
  new or updated course materials, assignment due dates that moved, and deadlines under 48 h that are still open.
- **Daily digest (08:00 your time):** today's classes, overdue items, everything due in the next 7 days, unread notifications.
- **Class reminders, 30 min before each class.** Classes come from Moodle calendar sessions (attendance,
  BigBlueButton, Zoom, Teams, or timed course events), plus an optional iCal timetable feed.
- **Token expiry:** an early warning 5 days before the token is estimated to expire, and a daily
  message if it has already stopped working.
- **Health alerts:** "⚠️ Can't reach Moodle" (or "🛠️ Moodle is in maintenance") after 2 failed runs in a row,
  repeated every 6 h, and "✅ reachable again" once it's back. A one-off blip stays quiet. You also get one alert
  if the same part (e.g. grades) can't be read for 3 runs in a row. If posting to chat itself fails, the run
  fails, so GitHub emails you.

Works with **any university's Moodle** that allows the official Moodle mobile app. The default is
VILNIUS TECH (`moodle.vilniustech.lt`); see [Using another university's Moodle](#using-another-universitys-moodle).
It is **read-only**: `watcher.py` refuses any Moodle function not on its read-only allowlist.
It uses an app token and never your password or authenticator; for the reasoning, see the worked example in
[docs/feasibility-vilniustech.md](docs/feasibility-vilniustech.md).

## Setup: fork this repo → follow [docs/SETUP.md](docs/SETUP.md)
*Want it fully private? Use "Use this template → Private" instead; you'll merge updates manually
(see [SETUP §2b](docs/SETUP.md#2b-alternative-a-private-copy-from-the-template)).*

The short version, for people comfortable with a terminal:

### 1. Fork
Click **Fork** on https://github.com/kings1ay3r/moodle-watch. Then in **your** fork open **Actions** and click
**"I understand my workflows, go ahead and enable them"**: new forks start with scheduled workflows turned off.
```bash
gh repo fork kings1ay3r/moodle-watch --clone && cd moodle-watch
gh repo set-default <you>/moodle-watch      # so the gh commands below target your fork
```
**Updates:** click **Sync fork** on your fork's page, or run `gh repo sync <you>/moodle-watch`.
Until you add the secrets below, every run skips with one log line instead of failing.

**What a public fork shows:** run logs show only counts (`ok: 2 alert(s), 1 class(es) in view…`) and your repo
*variables* (e.g. `MOODLE_URL`, `WATCH_TZ`). Secrets (token, webhook, bot token) are encrypted and masked. Course
names, titles, grades and your name never appear in logs or saved state, and a test enforces that on every push
([tests/](tests/)). Forks are public and unlimited on Actions minutes; private copies get 2,000 a month.

### 2. Chat webhook
**Slack (free workspace):** at https://api.slack.com/apps choose *Create New App → From scratch* and pick
your workspace. Then *Incoming Webhooks → On → Add New Webhook to Workspace*, choose a channel (e.g. `#uni`),
and copy the URL.

**Mattermost:** *Integrations → Incoming Webhooks → Add*. If Integrations is missing, your admin has webhooks turned off.

**Discord:** *Channel settings → Integrations → Webhooks → New Webhook → Copy URL*.

```bash
gh secret set CHAT_WEBHOOK_URL                      # paste the webhook URL when asked (run inside your copy)
gh variable set CHAT_FLAVOR --body slack            # or mattermost / discord
```

### 3. Moodle token (sign in once)
```bash
python3 get_token.py --repo <you>/moodle-watch                 # VILNIUS TECH
python3 get_token.py --repo <you>/moodle-watch --url https://moodle.your-uni.edu
```
It first checks that your Moodle allows the mobile app. Then it opens the app sign-in in Chrome: sign in as
usual, including your authenticator, and copy the `moodlemobile://token=…` value from DevTools. The script
shows exactly where to find it. It checks the token and stores it as the `MOODLE_TOKEN` secret without ever
printing it. It also sets `MOODLE_URL` and `MOODLE_TOKEN_ISSUED`, which powers the expiry early warning.

**Renewing:** run the same command again. Add `--valid-until YYYY-MM-DD` if you know the real expiry date
(see *Moodle → Preferences → Security keys*).

### 4. First run
```bash
gh workflow run "Moodle watcher"
```
The first run posts "✅ Moodle watcher connected" and a digest. It records what already exists, so you
aren't flooded with old items. Alerts start from the second run.

### 5. Recommended on Slack: an on-time digest and class reminders
GitHub runs scheduled workflows "when it can": runs start 5–15 min late, and on busy days whole stretches are
skipped for hours. Without a bot token, the morning digest goes out on the first run after `DIGEST_HOUR`, which
can be mid-afternoon, and a run that finds a class reminder due within 40 min **waits** for the exact moment
(about 15 Actions minutes per class; private repos get 2,000 free minutes a month).
With a Slack bot token, every run books the next digest (at `DIGEST_HOUR`:00) and each class reminder in Slack
with `chat.scheduleMessage`, so they arrive on the minute however late GitHub runs. Each run re-books the digest
with fresh content.

1. In the same Slack app: *OAuth & Permissions → Bot Token Scopes → add `chat:write`*, then click
   *Install to Workspace* and copy the **Bot User OAuth Token** (`xoxb-…`).
2. In your channel, type `/invite @<your app name>`.
3. Find the channel ID under *channel name → About*, at the bottom (`C0…`).
```bash
gh secret set SLACK_BOT_TOKEN                       # paste the xoxb- token
gh variable set SLACK_CHANNEL_ID --body C0XXXXXXX
```
If booking ever fails (for example, the bot isn't in the channel), the watcher falls back to sending from a run.

To change the digest time (default 08:00 local): `gh variable set DIGEST_HOUR --body 7`.

## Using another university's Moodle
1. Pass `--url https://your-moodle` to `get_token.py`. It tells you right away if your Moodle has the
   mobile app service turned off; if so, this tool can't work there. It then saves `MOODLE_URL` for you.
2. Set your time zone, so the digest and class times are in local time:
   ```bash
   gh variable set WATCH_TZ --body Europe/Berlin
   ```
3. The schedule in `.github/workflows/watch.yml` is in **UTC** and covers 04:07–21:37 UTC. If you're far from
   UTC, shift the hour ranges in the `cron:` lines.

Course names are shown without a trailing "(…)" suffix. If your university's Moodle uses
username/password sign-in inside the app instead of a browser sign-in, the launch link may not work.

## Settings
Set these as repo **variables** (`gh variable set NAME --body VALUE`) unless marked secret.

| Name | Default | |
|---|---|---|
| `MOODLE_TOKEN` (secret) | (none) | Set by `get_token.py` |
| `CHAT_WEBHOOK_URL` (secret) | (none) | Incoming-webhook URL |
| `CHAT_FLAVOR` | `slack` | `slack`, `mattermost` or `discord` |
| `MOODLE_URL` | `https://moodle.vilniustech.lt` | Your Moodle (set by `get_token.py`) |
| `WATCH_TZ` | `Europe/Vilnius` | Your time zone |
| `DIGEST_HOUR` / `ALERT_HOURS` | `8` / `48` | Digest hour; "deadline soon" threshold |
| `CLASS_LEAD_MIN` / `CLASS_WAIT_MAX_MIN` | `30` / `40` | Reminder lead time; longest a run waits |
| `MOODLE_TOKEN_ISSUED` | (none) | Set by `get_token.py` |
| `MOODLE_TOKEN_EXPIRES` | (none) | Real expiry date, if known (`--valid-until`). Takes priority over the estimate |
| `TOKEN_LIFETIME_DAYS` / `TOKEN_WARN_DAYS` | `84` / `5` | Assumed token lifetime; warn this many days ahead |
| `SLACK_BOT_TOKEN` (secret) + `SLACK_CHANNEL_ID` | (none) | Exact-time reminders (step 5) |
| `DOWN_ALERT_AFTER` / `DOWN_REMIND_HOURS` | `2` / `6` | "Can't reach Moodle" after N failed runs; repeat every N hours |
| `SECTION_ALERT_AFTER` | `3` | Alert when one part (grades, forums…) fails this many runs in a row |
| `CLASS_ICAL_URL` (secret) | (none) | Extra `.ics` timetable for classes Moodle doesn't list |

A variable you leave unset uses the default.

## Local testing
```bash
MOODLE_TOKEN=… python3 watcher.py --dry-run --digest --state /tmp/state.json
```

## Notes
- **State** (what was already seen) is kept in the Actions cache as ids, timestamps and hashes. If it's
  lost, which happens after 7 days with no runs, the next run starts fresh: one "connected" message and no flood.
- **Token lifetime** is set by your university. Moodle's API doesn't reveal a token's expiry date, so the early
  warning **estimates** it as `MOODLE_TOKEN_ISSUED` + 84 days (Moodle's 12-week default), unless you set
  `MOODLE_TOKEN_EXPIRES`. If your university uses a different lifetime, set `TOKEN_LIFETIME_DAYS`. The
  "token stopped working" alert still catches it either way.
- **Actions minutes:** about 36 runs a day comes to roughly 1,100 minutes a month, plus class-reminder waits
  if you skip step 5. Private repos get 2,000 free minutes a month; public repos and forks are unlimited.
- **The 60-day rule:** GitHub turns off scheduled workflows in *public* repos (forks included) after 60 days
  without activity. The watcher re-enables its own workflow through the GitHub API once a day, so a quiet fork
  keeps running without dummy commits. If it ever stops anyway, GitHub emails you: re-enable it in **Actions**.
- **Contributing:** see [CONTRIBUTING.md](CONTRIBUTING.md).
- Check your university's rules on API use. This uses the same API and token as the official Moodle app.

## License
MIT. See [LICENSE](LICENSE).
