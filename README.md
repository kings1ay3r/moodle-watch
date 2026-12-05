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

Works with **any university's Moodle** that allows the official Moodle mobile app. The default is
VILNIUS TECH (`moodle.vilniustech.lt`); see [Using another university's Moodle](#using-another-universitys-moodle).
It is **read-only**: `watcher.py` refuses any Moodle function not on its read-only allowlist.
It uses an app token and never your password or authenticator; for the reasoning, see the worked example in
[docs/feasibility-vilniustech.md](docs/feasibility-vilniustech.md).

## Two ways to get your own copy
| | **A. Fork** (easy updates) | **B. Use this template → Private** (most private) |
|---|---|---|
| Visibility | Public, like this repo | Private |
| Who can see your run logs | Anyone (they show counts only, see below) | Only you |
| Getting updates | One click: **Sync fork** | A few git commands |
| Actions minutes | Unlimited (public repos) | 2,000 free a month (the watcher uses about 1,100) |
| Extra step | Turn on workflows in the Actions tab once | None |

**What a public fork exposes:** run logs show only counts (`ok: 2 alert(s), 1 class(es) in view…`) and the names
of your repo *variables* with their values (e.g. `MOODLE_URL`, `WATCH_TZ`, `SLACK_CHANNEL_ID`). Secrets (the token,
webhook and bot token) are encrypted and masked. Course names, titles, grades and your name never appear in logs or
saved state, and a test on every push enforces that ([tests/](tests/)). If even that is too much, choose B.

## Setup (about 10 minutes)
The short version for people comfortable with a terminal. For step-by-step detail, troubleshooting and
other browsers, see [docs/SETUP.md](docs/SETUP.md).

### 1. Your own copy
**A. Fork:** click **Fork** on https://github.com/kings1ay3r/moodle-watch, then in *your* fork open **Actions** and click
**"I understand my workflows, go ahead and enable them"**. GitHub turns scheduled workflows off in new forks until you do.
```bash
gh repo fork kings1ay3r/moodle-watch --clone && cd moodle-watch
```
In a fork, also run `gh repo set-default <you>/moodle-watch` once, so the `gh secret` and `gh variable`
commands below go to **your** fork, not to this repo.
Updates: click **Sync fork** on your fork's page, or run `gh repo sync <you>/moodle-watch`.

**B. Private copy:** click **Use this template → Create a new repository**, choose **Private**, then create it.
```bash
gh repo create moodle-watcher --private --template kings1ay3r/moodle-watch --clone && cd moodle-watcher
```
Updates (template copies don't share history with this repo, hence the extra flag the first time):
```bash
git remote add upstream https://github.com/kings1ay3r/moodle-watch.git
git fetch upstream && git merge upstream/main --allow-unrelated-histories
```

Either way, until you add the secrets below every run skips with one log line instead of failing.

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
python3 get_token.py --repo <you>/moodle-watcher                 # VILNIUS TECH
python3 get_token.py --repo <you>/moodle-watcher --url https://moodle.your-uni.edu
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

### 5. Optional: exact-time class reminders on Slack
Without this, a run that finds a class reminder due within 40 min **waits** for the exact moment, because
GitHub's cron starts 5–15 min late. That costs about 15 Actions minutes per class, and private repos get
2,000 free minutes a month. With a Slack bot token, Slack books each reminder at the exact time, so no run waits:

1. In the same Slack app: *OAuth & Permissions → Bot Token Scopes → add `chat:write`*, then click
   *Install to Workspace* and copy the **Bot User OAuth Token** (`xoxb-…`).
2. In your channel, type `/invite @<your app name>`.
3. Find the channel ID under *channel name → About*, at the bottom (`C0…`).
```bash
gh secret set SLACK_BOT_TOKEN                       # paste the xoxb- token
gh variable set SLACK_CHANNEL_ID --body C0XXXXXXX
```
If booking ever fails (for example, the bot isn't in the channel), the watcher falls back to waiting.

## Using another university's Moodle
1. Pass `--url https://your-moodle` to `get_token.py`. It tells you right away if your Moodle has the
   mobile app service turned off; if so, this tool can't work there. It then saves `MOODLE_URL` for you.
2. Set your time zone, so the digest and class times are in local time:
   ```bash
   gh variable set WATCH_TZ --body Europe/Berlin
   ```
3. The schedule in `.github/workflows/watch.yml` is in **UTC** and covers 04:00–21:30 UTC. If you're far from
   UTC, shift the hour range in the `cron:` line.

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
