# Contributing

Thanks for helping! Bug reports, support for other universities' Moodle setups, and docs fixes are all welcome.

## How
1. **Fork** this repo and clone your fork.
2. Create a branch: `git checkout -b fix-something`.
3. Make your change and run the tests (standard library only, nothing to install):
   ```bash
   python3 -I -m unittest discover -s tests -v
   ```
4. Push the branch to your fork and open a **pull request** against `main`.

## What CI does with your pull request
- The **Tests** workflow runs on every push and pull request, **with no secrets**.
- The **Moodle watcher** workflow never runs on pull requests (only on its schedule or when started by hand), so
  a PR can't reach anyone's Moodle token, webhook or chat.
- If you run your fork's watcher yourself, your secrets stay in your fork. GitHub never passes them to pull
  requests.

## Rules that keep users safe
- **Read-only.** `watcher.py` may only call Moodle functions listed in `READ_ONLY_FUNCTIONS`. Don't add write
  functions (submitting, posting, messaging).
- **Nothing personal in logs or state.** Many users run this in public forks with public run logs. Never `print`
  course names, titles, grades, names, locations or message text. Log counts and section labels only. The state
  file holds ids, timestamps and hashes only (use `h()` for anything readable). The log-leak test in
  `tests/test_watcher.py` fails if a fixture string reaches stdout/stderr or the state file. If you add a new kind
  of data, add its fixture string to `SENSITIVE` in `tests/mock_moodle.py`.
- **Standard library only**, so the workflow needs no install step and there are no supply-chain dependencies.
- **Settings:** read them with `env("NAME", "default")`, never `os.environ.get(name, default)`: GitHub passes
  unset repo variables as empty strings. Add new ones to the workflow's `env:` block and to the settings tables
  in `README.md` and `docs/SETUP.md`.
- **Never commit secrets** (tokens, webhook URLs, `state.json`). `.gitignore` covers `state.json` and `.env`.

## Supporting another university
If your Moodle works differently (other class-session activities, a different calendar setup, a sign-in flow
`get_token.py` doesn't handle), open an issue with the details. Leave out personal data, and include what
`tool_mobile_get_public_config` returns for your site (step 1 of `docs/SETUP.md`).
