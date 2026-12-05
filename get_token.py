#!/usr/bin/env python3
"""Get a Moodle mobile-app token through your normal sign-in (SSO and MFA included),
check it works, and store it in your GitHub repo without showing it.

Usage:
  python3 get_token.py --repo <owner/repo>                    # VILNIUS TECH (default)
  python3 get_token.py --repo <owner/repo> --url https://moodle.example.edu
  python3 get_token.py --repo <owner/repo> --valid-until 2027-02-27   # if you know the expiry
  python3 get_token.py --print                                # just print it (careful)

With --repo it sets:
  secret   MOODLE_TOKEN          the token
  variable MOODLE_URL            your Moodle address
  variable MOODLE_TOKEN_ISSUED   today's date, for the expiry early warning
  variable MOODLE_TOKEN_EXPIRES  only with --valid-until (otherwise removed)

How it works: launch.php is what the official Moodle app opens. After you sign in,
Moodle redirects the browser to  moodlemobile://token=<base64>.  The browser can't
open that link, so you copy it from DevTools and paste it here. The base64 part
decodes to  md5(site + passport):::TOKEN[:::privatetoken].
"""
from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import date

DEFAULT_SITE = "https://moodle.vilniustech.lt"

STEPS = """
1. In Chrome, open DevTools (Cmd+Opt+I / Ctrl+Shift+I) → Network tab → tick "Preserve log".
2. In that same tab, open the link below. Sign in (SSO + authenticator) if asked:

   {url}

3. The page will seem to do nothing. That's expected. In DevTools find the
   request to  launch.php  → Headers → Response Headers → "location", OR look in
   the Console for:  Failed to launch 'moodlemobile://token=...'
   (If Chrome offers to open the Moodle app, click Cancel.)
4. Copy the whole  moodlemobile://token=...  value and paste it below
   (input is hidden).
"""


def post_json(url: str, payload) -> object:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json",
                                          "User-Agent": "moodle-watcher/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def check_site(site: str) -> None:
    """Ask the Moodle whether the mobile-app API (which this tool relies on) is on."""
    try:
        res = post_json(f"{site}/lib/ajax/service-nologin.php?info=tool_mobile_get_public_config",
                        [{"index": 0, "methodname": "tool_mobile_get_public_config", "args": {}}])
        cfg = res[0]["data"] if not res[0].get("error") else None
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, IndexError, TypeError) as e:
        raise SystemExit(f"Couldn't reach a Moodle at {site} ({e}). Check the --url.")
    if cfg is None:
        raise SystemExit(f"{site} didn't answer the Moodle app check. Is it a Moodle site, "
                         "and is the mobile app allowed there?")
    if not cfg.get("enablewebservices") or not cfg.get("enablemobilewebservice"):
        raise SystemExit(f"{cfg.get('sitename', site)} has the Moodle mobile app service turned "
                         "off, so this watcher can't work there. Your Moodle admins would have "
                         "to enable it (Site administration → Mobile app).")
    print(f"✓ {cfg.get('sitename', site)}: Moodle mobile app service is on.")
    if cfg.get("typeoflogin") == 1:
        print("  Note: this Moodle signs in inside the app with username/password. If the link "
              "below shows an error, your site may not support the browser launch flow.")


def decode(pasted: str, passport: str, site: str) -> str:
    m = re.search(r"token=([A-Za-z0-9+/=%_-]+)", pasted.strip())
    raw = urllib.parse.unquote(m.group(1) if m else pasted.strip())
    raw += "=" * (-len(raw) % 4)
    try:
        parts = base64.b64decode(raw.replace("-", "+").replace("_", "/")).decode().split(":::")
    except Exception:
        raise SystemExit("That doesn't look like a moodlemobile://token=... value.")
    if len(parts) < 2:
        raise SystemExit("Decoded value has no token in it.")
    if parts[0] != hashlib.md5((site + passport).encode()).hexdigest():
        raise SystemExit("Signature mismatch: this token came from a different launch "
                         "link or site. Run the script again and use the new link.")
    return parts[1]


def check_token(site: str, token: str) -> str:
    data = urllib.parse.urlencode({"wstoken": token, "moodlewsrestformat": "json",
                                   "wsfunction": "core_webservice_get_site_info"}).encode()
    with urllib.request.urlopen(f"{site}/webservice/rest/server.php", data, timeout=30) as r:
        info = json.load(r)
    if "exception" in info:
        raise SystemExit(f"Moodle rejected the token: {info.get('message')}")
    return f"{info.get('fullname')} on {info.get('sitename')}"


def repo_variable(repo: str | None, name: str) -> str:
    """Read a repo variable with gh (empty if unset, gh missing, or no repo)."""
    if not repo:
        return ""
    try:
        r = subprocess.run(["gh", "variable", "get", name, "--repo", repo],
                           capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def gh(*args: str, stdin: str | None = None, check: bool = True) -> None:
    subprocess.run(["gh", *args], input=stdin.encode() if stdin else None, check=check,
                   stdout=subprocess.DEVNULL if not check else None,
                   stderr=subprocess.DEVNULL if not check else None)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--repo", help="GitHub repo to store the token and settings in")
    g.add_argument("--print", action="store_true", help="print the token instead")
    p.add_argument("--url", help="your Moodle address (default: $MOODLE_URL, then the repo's "
                   f"MOODLE_URL variable, then {DEFAULT_SITE})")
    p.add_argument("--valid-until", metavar="YYYY-MM-DD",
                   help="the token's real expiry date, if you know it")
    p.add_argument("--no-open", action="store_true", help="don't open the browser")
    args = p.parse_args()

    # Order: --url, $MOODLE_URL, the repo's MOODLE_URL variable, VILNIUS TECH.
    # (Reading the repo variable stops a renewal from resetting another university's URL.)
    site = (args.url or os.environ.get("MOODLE_URL") or repo_variable(args.repo, "MOODLE_URL")
            or DEFAULT_SITE).strip().rstrip("/")
    if not site.startswith("https://"):
        raise SystemExit("--url must start with https://")
    if args.valid_until:
        try:
            date.fromisoformat(args.valid_until)
        except ValueError:
            raise SystemExit("--valid-until must be a date like 2027-02-27")

    check_site(site)
    passport = secrets.token_hex(8)
    url = (f"{site}/admin/tool/mobile/launch.php?service=moodle_mobile_app"
           f"&passport={passport}&urlscheme=moodlemobile")
    print(STEPS.format(url=url))
    if not args.no_open:
        input("Press Enter once DevTools is open with Preserve log ticked… ")
        webbrowser.open(url)

    token = decode(getpass.getpass("Paste moodlemobile://token=… : "), passport, site)
    print("✓ Token works for", check_token(site, token))
    issued = date.today().isoformat()

    if args.print:
        print(f"\nMOODLE_TOKEN = {token}\nMOODLE_URL = {site}\nMOODLE_TOKEN_ISSUED = {issued}"
              + (f"\nMOODLE_TOKEN_EXPIRES = {args.valid_until}" if args.valid_until else ""))
        return 0

    gh("secret", "set", "MOODLE_TOKEN", "--repo", args.repo, stdin=token)
    gh("variable", "set", "MOODLE_URL", "--repo", args.repo, "--body", site)
    gh("variable", "set", "MOODLE_TOKEN_ISSUED", "--repo", args.repo, "--body", issued)
    if args.valid_until:
        gh("variable", "set", "MOODLE_TOKEN_EXPIRES", "--repo", args.repo, "--body", args.valid_until)
    else:  # an expiry date from an older token would be wrong now
        gh("variable", "delete", "MOODLE_TOKEN_EXPIRES", "--repo", args.repo, check=False)
    print(f"✓ Stored MOODLE_TOKEN, MOODLE_URL and MOODLE_TOKEN_ISSUED={issued} in {args.repo}.")
    print("  The watcher picks them up on its next run.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
