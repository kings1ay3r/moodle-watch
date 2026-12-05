# Setup guide: Moodle watcher for anyone

This guide takes you from nothing to Moodle alerts in your chat app in about **20 minutes**.
You don't need to know how to code, just follow the steps in order. It works for **any university's Moodle**
that allows the official Moodle mobile app (most do).

**What you get:**
- 🔔 Alerts for new announcements, forum posts, grades, new course files, changed due dates, and deadlines under 48 h
- ☀️ A morning digest of today's classes, overdue work and everything due this week
- ⏰ A reminder 30 minutes before each class
- 🔑 A warning when your Moodle token needs renewing
- ⚠️ A heads-up if Moodle is down or in maintenance, and when it's back

**Costs:** free. It runs on GitHub Actions in your own copy of the repo and posts to a free Slack,
Discord or Mattermost channel.

---

## Contents
0. [Before you start](#0-before-you-start)
1. [Check your university's Moodle works](#1-check-your-universitys-moodle-works)
2. [Fork the repo](#2-fork-the-repo) (or [2b: a private copy](#2b-alternative-a-private-copy-from-the-template))
3. [Set up a chat channel](#3-set-up-a-chat-channel)
4. [Install the GitHub command-line tool](#4-install-the-github-command-line-tool)
5. [Tell the watcher about your Moodle and chat](#5-tell-the-watcher-about-your-moodle-and-chat)
6. [Get your Moodle token](#6-get-your-moodle-token)
7. [Turn it on and test it](#7-turn-it-on-and-test-it)
8. [Optional extras](#8-optional-extras)
9. [Renewing the token](#9-renewing-the-token)
10. [Troubleshooting](#10-troubleshooting)
11. [Security: read this once](#11-security-read-this-once)
12. [Stopping or removing it](#12-stopping-or-removing-it)

---

## 0. Before you start
You need:
- A **GitHub account** (free): https://github.com/signup
- A computer with **Python 3.9+** (check by running `python3 --version` in a terminal).
  macOS and Linux usually have it. On Windows, install it from https://www.python.org/downloads/ and tick "Add to PATH".
  On Windows, type `python` (or `py`) wherever this guide says `python3`.
- **Google Chrome** (or Edge or Firefox) for the one-time sign-in.
- Your normal university sign-in, including your authenticator app if your university uses one.

> **Terminal** = *Terminal* on macOS, *PowerShell* on Windows. Commands in grey boxes are typed or pasted there.

## 1. Check your university's Moodle works
Find your Moodle address: it's what's in your browser bar on the Moodle home page, e.g. `https://moodle.example.edu`.
Then run this, replacing the address:

```bash
curl -s "https://moodle.example.edu/lib/ajax/service-nologin.php" -H "Content-Type: application/json" --data '[{"index":0,"methodname":"tool_mobile_get_public_config","args":{}}]'
```

Look for `"enablemobilewebservice":1` in the output.
- ✅ **1**: your university is supported. Carry on.
- ❌ **0**, or an error: your university has the Moodle app turned off, and this watcher can't work there.
  (You can still use *Moodle → Calendar → Export → Get calendar URL* for deadlines in Google Calendar.)

*No curl, or not sure how to read the output? Skip ahead: `get_token.py` in step 6 runs the same check first
and stops with a plain-English message if your Moodle isn't supported.*

## 2. Fork the repo
The watcher lives at **https://github.com/kings1ay3r/moodle-watch**.

1. Open it and click **Fork → Create fork**.
2. In **your** fork, click the **Actions** tab, then **"I understand my workflows, go ahead and enable them"**.
   New forks start with scheduled workflows turned off, and nothing runs until you click this.
3. Download it and point `gh` at your fork, which steps 5–6 need. (If you haven't installed `gh` yet, do step 4
   first and come back.)
   ```bash
   gh repo clone <you>/moodle-watch
   ```
   ```bash
   cd moodle-watch
   ```
   ```bash
   gh repo set-default <you>/moodle-watch
   ```
4. **Updating later:** on your fork's GitHub page click **Sync fork → Update branch**, or run
   `gh repo sync <you>/moodle-watch`.

Until you finish the setup, each scheduled run just logs `MOODLE_TOKEN is not set: skipping` and stays green,
so no failure emails.

> **Forks are always public.** Anyone can read your fork's run logs, but they show only counts, never course
> names, titles, grades or your name (a test enforces this on every change). They do show your settings
> *variables* such as your Moodle address and timezone. Secrets like your token and webhook are always hidden.
> If you'd rather nothing at all be public, use [2b](#2b-alternative-a-private-copy-from-the-template) instead.

### 2b. Alternative: a private copy from the template
Choose this if you want your repo, its logs and its settings completely private. The catch: updates are manual,
and private repos get 2,000 free Actions minutes a month (the watcher uses about 1,100).
1. Open https://github.com/kings1ay3r/moodle-watch and click **Use this template → Create a new repository**.
2. Name it `moodle-watch`, choose **Private**, and click **Create repository**. With the same name, every
   command in this guide works as written.
3. Download it:
   ```bash
   gh repo clone <you>/moodle-watch
   ```
   ```bash
   cd moodle-watch
   ```
4. **Updating later** (inside the folder; the extra flag is only needed the first time):
   ```bash
   git remote add upstream https://github.com/kings1ay3r/moodle-watch.git
   ```
   ```bash
   git fetch upstream && git merge upstream/main --allow-unrelated-histories && git push
   ```

## 3. Set up a chat channel
Choose **one**. If you have no preference, use **Slack** or **Discord**: both are free and have good phone apps.

### Option A: Slack (recommended, and it gets exact class reminders)
1. If you don't have a workspace, create a free one at https://slack.com/get-started and make a channel, e.g. `#uni`.
2. Go to https://api.slack.com/apps → **Create New App → From scratch**. Name it `Moodle`, pick your workspace.
3. Left menu → **Incoming Webhooks** → switch **On** → **Add New Webhook to Workspace** → choose `#uni` → **Allow**.
4. Copy the URL that starts with `https://hooks.slack.com/services/…`. That's your **webhook URL**.
5. *(Optional, for to-the-minute class reminders: see [8.1](#81-exact-class-reminders-slack-only).)*

### Option B: Discord
1. In your server, hover a channel → ⚙️ **Edit Channel → Integrations → Webhooks → New Webhook**.
2. Click **Copy Webhook URL**. That's your **webhook URL**.

### Option C: Mattermost
1. **Main menu → Integrations → Incoming Webhooks → Add Incoming Webhook**. Pick a channel and save.
2. Copy the URL. If you can't see *Integrations*, your Mattermost admin has webhooks turned off. Use Slack or Discord instead.

> Treat the webhook URL like a password: anyone who has it can post in your channel.

## 4. Install the GitHub command-line tool
The tool is called `gh`. It lets the setup script store your secrets in GitHub without you ever pasting them into a web page.

- **macOS:** `brew install gh` (no Homebrew? see https://brew.sh), or download it from https://cli.github.com
- **Windows:** `winget install --id GitHub.cli`
- **Linux:** https://github.com/cli/cli/blob/trunk/docs/install_linux.md

Then sign in, choosing *GitHub.com → HTTPS → Login with a web browser*:
```bash
gh auth login
```

## 5. Tell the watcher about your Moodle and chat
Run these in a terminal. Replace `<you>` with your GitHub username, and the values in quotes.

**Your Moodle address** (skip this only if you're at VILNIUS TECH, which is the default).
`get_token.py` in step 6 reads this variable, checks it, and saves it again, so you can set it here or pass
`--url` there:
```bash
gh variable set MOODLE_URL --repo <you>/moodle-watch --body "https://moodle.example.edu"
```

**Your timezone** ([list of names](https://en.wikipedia.org/wiki/List_of_tz_database_time_zones), default `Europe/Vilnius`):
```bash
gh variable set WATCH_TZ --repo <you>/moodle-watch --body "Europe/Berlin"
```

**Your chat app** (`slack`, `discord` or `mattermost`):
```bash
gh variable set CHAT_FLAVOR --repo <you>/moodle-watch --body slack
```

**Your webhook URL.** This asks you to paste it, and it's stored encrypted:
```bash
gh secret set CHAT_WEBHOOK_URL --repo <you>/moodle-watch
```

## 6. Get your Moodle token
The token is a key the official Moodle app uses. You get it **once** by signing in normally (authenticator included).
The script checks it works and stores it in GitHub **without showing it on screen**.

From inside the `moodle-watch` folder (step 2), run:
```bash
python3 get_token.py --repo <you>/moodle-watch
```
Not at VILNIUS TECH and skipped `MOODLE_URL` in step 5? Add your address:
```bash
python3 get_token.py --repo <you>/moodle-watch --url https://moodle.example.edu
```

First it checks your Moodle and prints `✓ <University>: Moodle mobile app service is on.` If it says the
service is **off**, stop here: your university doesn't allow the Moodle app (see step 1).
Then it prints a link and waits:
1. **Open Chrome DevTools first:** press `Cmd+Opt+I` (Mac) or `F12` (Windows), click the **Network** tab, and tick
   **Preserve log**.
2. Go back to the terminal and press **Enter**. The link opens in Chrome.
   *If it opens in a new tab without DevTools, open DevTools there, tick Preserve log again, and reload the page.*
3. **Sign in** as usual if asked (university login and authenticator).
4. The page will look like it did nothing, or Chrome will ask "Open Moodle?". Click **Cancel**. This is expected.
5. In the DevTools **Network** list, click the row named **`launch.php`** → **Headers** → scroll to
   **Response Headers** → find **`location`**. Its value starts with `moodlemobile://token=`.
   - Alternative: the **Console** tab shows `Failed to launch 'moodlemobile://token=…'`.
6. Copy the whole `moodlemobile://token=…` value, paste it into the terminal and press **Enter**.
   Nothing shows as you paste; that's normal.

✅ Success looks like:
```
✓ Token works for <Your Name> on <University>
✓ Stored MOODLE_TOKEN, MOODLE_URL and MOODLE_TOKEN_ISSUED=<today> in <you>/moodle-watch.
```
`MOODLE_TOKEN_ISSUED` (today's date) is what lets the watcher warn you before the token expires (see step 9).

**Firefox:** DevTools is `Cmd+Opt+E` / `Ctrl+Shift+E`, where you tick *Persist Logs* in ⚙️. The rest is the same.
**Safari:** turn on *Settings → Advanced → Show features for web developers* first, then use `Cmd+Opt+I`.

## 7. Turn it on and test it
Make sure the schedule is on (it's harmless if it already is), then start a run:
```bash
gh workflow enable "Moodle watcher" --repo <you>/moodle-watch
```
```bash
gh workflow run "Moodle watcher" --repo <you>/moodle-watch
```

After about a minute you should get **"✅ Moodle watcher connected … watching N course(s)"**, followed by your digest.
Check the result:
```bash
gh run list --repo <you>/moodle-watch --limit 3
```

From now on it runs **every 30 minutes, about 06:00–23:30**. GitHub's scheduler can start runs 5–15 minutes late; that's normal.
The first run only records what already exists. Alerts start from the second run, so you won't get a flood of old items.

## 8. Optional extras

### 8.1 Exact class reminders (Slack only)
With only a webhook, a run that finds a class starting soon has to *wait* until 30 minutes before it, which uses Actions
minutes. With a Slack bot token, the watcher books each reminder with Slack as soon as the class shows up (today's and
tomorrow's classes), and Slack delivers it at the exact time. If a class moves, the old booking is cancelled. If booking
fails (for example, the bot isn't in the channel), it falls back to waiting.
1. https://api.slack.com/apps → your `Moodle` app → **OAuth & Permissions** → **Bot Token Scopes** → add **`chat:write`**.
2. Click **Install to Workspace** (or *Reinstall*), then copy the **Bot User OAuth Token** (`xoxb-…`).
3. In Slack, open `#uni` and type `/invite @Moodle`.
4. Get the channel ID: right-click the channel → **View channel details** → it's at the bottom (`C0…`).
5. Store both:
   ```bash
   gh secret set SLACK_BOT_TOKEN --repo <you>/moodle-watch
   ```
   ```bash
   gh variable set SLACK_CHANNEL_ID --repo <you>/moodle-watch --body C0XXXXXXX
   ```

### 8.2 Classes that aren't in Moodle
Classes are read from Moodle's calendar: attendance sessions, BigBlueButton, Zoom and Teams meetings, and timed course events.
If your timetable lives somewhere else and offers an **iCal / .ics link**, add it:
```bash
gh secret set CLASS_ICAL_URL --repo <you>/moodle-watch
```

### 8.3 Settings you can change
Set any of these with `gh variable set NAME --repo <you>/moodle-watch --body VALUE`:

| Variable | Default | What it does |
|---|---|---|
| `MOODLE_URL` | `https://moodle.vilniustech.lt` | Your Moodle address |
| `WATCH_TZ` | `Europe/Vilnius` | Timezone for the digest and reminder times |
| `CHAT_FLAVOR` | `slack` | `slack`, `discord` or `mattermost` |
| `DIGEST_HOUR` | `8` | Local hour the morning digest goes out |
| `ALERT_HOURS` | `48` | How early "deadline soon" alerts fire |
| `CLASS_LEAD_MIN` | `30` | Minutes before class for the reminder |
| `CLASS_WAIT_MAX_MIN` | `40` | Longest a run will wait to send a reminder on time (webhook mode) |
| `DOWN_ALERT_AFTER` | `2` | Failed runs in a row before "Can't reach Moodle" |
| `DOWN_REMIND_HOURS` | `6` | How often to repeat that alert while Moodle is down |
| `SECTION_ALERT_AFTER` | `3` | Runs in a row one part (grades, forums…) can fail before an alert |
| `MOODLE_TOKEN_ISSUED` | set by `get_token.py` | Date the token was made; the basis for the expiry estimate |
| `MOODLE_TOKEN_EXPIRES` | (none) | The token's real expiry date, if you know it. Takes priority over the estimate |
| `TOKEN_LIFETIME_DAYS` | `84` | Assumed token lifetime (Moodle's 12-week default) |
| `TOKEN_WARN_DAYS` | `5` | Start warning this many days before expiry |

A variable you leave unset uses its default.

**Changing the run hours:** edit the `cron:` line in `.github/workflows/watch.yml`. Times there are **UTC**.

## 9. Renewing the token
Tokens expire. Moodle's default is 12 weeks, but your university can set a different lifetime.

- **Early warning:** Moodle doesn't tell apps when a token expires, so the watcher **estimates** it as
  `MOODLE_TOKEN_ISSUED` + 84 days. From 5 days before that, you get a **🔑 "Moodle token expires in ~N days
  (estimated)"** message once a day. It goes inside the morning digest when the digest goes out on the same run.
- **If you know the real date** (*Moodle → Preferences → Security keys → Valid until*, if your university shows it),
  pass it when you create or renew the token, and the warning uses it instead of the estimate:
  ```bash
  python3 get_token.py --repo <you>/moodle-watch --valid-until 2027-02-27
  ```
  If your university uses a different lifetime, you can instead set
  `gh variable set TOKEN_LIFETIME_DAYS --repo <you>/moodle-watch --body 30`.
- **Backstop:** if the token stops working anyway, you get a **🔑 "token expired or revoked"** message once a day.

To renew, run the same command as in step 6 and sign in again. It keeps your `MOODLE_URL`, resets
`MOODLE_TOKEN_ISSUED` to today, and clears an old `MOODLE_TOKEN_EXPIRES` unless you pass `--valid-until` again:
```bash
python3 get_token.py --repo <you>/moodle-watch
```
Nothing else changes. The next run continues where it left off, including alerts for anything you missed.
**Logging out of Moodle in your browser does *not* affect the token.**

## 10. Troubleshooting

| Problem | Fix |
|---|---|
| `can't open file … get_token.py` | You're not in the repo folder. `cd moodle-watch` first (step 2). |
| `gh: command not found` | Do step 4. Then open a **new** terminal window. |
| `Signature mismatch` | You pasted a token from an older link. Run the script again and use the **new** link. |
| `That doesn't look like a moodlemobile://token=… value` | You copied only part of it. Copy the whole `location` value. |
| No `launch.php` row in DevTools | DevTools wasn't open before the page loaded. Open it, tick Preserve log, and **reload**. |
| Page shows a Moodle error about the mobile service | Your university blocks the mobile app (see step 1). |
| No "connected" message after the first run | Run `gh run view --repo <you>/moodle-watch --log` and look at the last lines. Usually the webhook URL is wrong: set it again (step 5). |
| Runs are green but nothing arrives, and the log says `MOODLE_TOKEN is not set: skipping` (or `CHAT_WEBHOOK_URL …`) | Setup isn't finished. Do step 6 (or step 5). |
| `… has the Moodle mobile app service turned off` | Your university doesn't allow the Moodle app. This watcher can't work there (step 1). |
| `Couldn't reach a Moodle at …` | Check the address: use the Moodle home page's `https://…` address with no path. |
| ⚠️ "Can't reach Moodle since …" | Moodle failed 2 runs in a row (about an hour). The reason in brackets says why: `timeout`, `HTTP 503`, `network error`. Usually Moodle itself is down, so wait: you get "✅ Moodle reachable again" when it's back, and a reminder every 6 h until then. If it lasts days, check that `MOODLE_URL` is right. |
| 🛠️ "Moodle is in maintenance" | Your university is updating Moodle. Its own maintenance note is included when it publishes one. Nothing to do. |
| ⚠️ "Couldn't read *grades* (or another part) for ~1 h" | That part failed 3 runs in a row while the rest works. The message includes Moodle's error. It often fixes itself; if not, your university may have turned that feature off for the app. |
| GitHub emails "Run failed: Moodle watcher" | Posting to chat failed, so the run failed on purpose (the log says `Couldn't post to chat (HTTP …)`). Check the webhook still exists and set `CHAT_WEBHOOK_URL` again (step 5). |
| 🔑 "expires in ~N days" | Normal early warning. Renew when convenient (step 9). |
| 🔑 "expired or revoked" every day | The token stopped working. Renew it (step 9). |
| Messages show raw `**stars**` or `<links|…>` | `CHAT_FLAVOR` doesn't match your app. Fix it (step 5). |
| Missing a course | Courses that ended over 4 months ago, or are hidden, are skipped on purpose. |
| Hit the Actions minutes limit (private repos get 2,000/month) | Use Slack exact reminders (8.1), or narrow the `cron:` hours. |
| Nothing ever runs | Open **Actions** in your fork and enable workflows (step 2). |
| Manual runs work, but no scheduled run after an hour | GitHub sometimes misses a new schedule. Make it register again: **Actions → Moodle watcher → ⋯ → Disable workflow**, then **Enable workflow**. Or run `gh workflow disable "Moodle watcher" --repo <you>/moodle-watch` and then `gh workflow enable "Moodle watcher" --repo <you>/moodle-watch`. Scheduled runs show `schedule` as the event in the run list. |
| `gh secret set` says "HTTP 403" or sets it on the wrong repo | Run `gh repo set-default <you>/moodle-watch`, or add `--repo <you>/moodle-watch`. |
| GitHub emailed "scheduled workflow disabled" | The repo was quiet for 60 days and the daily keepalive didn't run. Re-enable it under **Actions → Moodle watcher → Enable workflow**. |

**Test without posting anything.** This prints the messages instead of sending them:
```bash
MOODLE_TOKEN=<token> MOODLE_URL=https://moodle.example.edu python3 watcher.py --dry-run --digest --state /tmp/state.json
```

## 11. Security: read this once
- **The Moodle token is your account.** Anyone who has it could submit work or post as you. It lives only in GitHub's
  encrypted secrets, and `get_token.py` never prints it unless you ask for `--print`.
- **The watcher only reads.** `watcher.py` refuses any Moodle function that isn't on its read-only list.
- **Logs show counts only.** In a public fork anyone can read your run logs, so the watcher never logs course
  names, titles, grades or your name, and its saved state holds only ids, timestamps and hashes. A test enforces
  this on every change. Your settings *variables* do appear in logs; secrets never do. Want none of it public? Use
  a private copy ([2b](#2b-alternative-a-private-copy-from-the-template)).
- **Your password and authenticator are never stored.** You use them only in your own browser, once per token.
- **Revoke it anytime:** *Moodle → Preferences → Security keys* (if your university shows it), or ask Moodle support.
  The watcher then just goes quiet.
- **Check your university's IT rules** if you're unsure. This uses the same API and token as the official Moodle app.

## 12. Stopping or removing it
- **Pause:**
  ```bash
  gh workflow disable "Moodle watcher" --repo <you>/moodle-watch
  ```
- **Resume:**
  ```bash
  gh workflow enable "Moodle watcher" --repo <you>/moodle-watch
  ```
- **The 60-day rule:** GitHub turns off scheduled workflows in public repos (forks too) after 60 days without
  activity. The watcher re-enables its own workflow once a day through the GitHub API, so a fork keeps running
  with no commits from you.
- **Remove completely:** delete the repo on GitHub (*Settings → Danger Zone → Delete*). Then remove the Slack app or
  Discord webhook, and revoke the Moodle token (section 11).
