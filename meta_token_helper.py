"""Turns the short-lived token from the Graph API Explorer into the 3 secrets cross_poster.py needs.

    python meta_token_helper.py

Asks for the app id, app secret and the short-lived user token (META_SETUP.md, steps 3-5), then:
  1. exchanges the user token for a long-lived one (60 days);
  2. lists your Pages with their Page token (a Page token made from a long-lived user token
     never expires) and the linked Instagram professional account;
  3. checks the permissions and that the Page token does not expire;
  4. optionally saves the values to .env and/or sends them to the GitHub secrets with the gh CLI.
Nothing is sent anywhere except graph.facebook.com (and GitHub, only if you say yes).
"""
import getpass
import os
import shutil
import subprocess
import sys
from pathlib import Path

import requests

from cross_poster import GRAPH_VERSION, _graph_url

BASE_DIR = Path(__file__).resolve().parent
ENV_FILE = BASE_DIR / ".env"
NEEDED = ["pages_show_list", "pages_read_engagement", "pages_manage_posts",
          "instagram_basic", "instagram_content_publish"]
GH_FALLBACK = r"C:\Program Files\GitHub CLI\gh.exe"


def ask(label, secret=False, default=""):
    shown = f" [{default[:4]}...]" if default and secret else (f" [{default}]" if default else "")
    value = (getpass.getpass if secret else input)(f"{label}{shown}: ").strip()
    return value or default


def graph_get(path, token=None, params=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    resp = requests.get(_graph_url(path), headers=headers, params=params or {}, timeout=60)
    data = resp.json()
    if resp.status_code >= 400 or (isinstance(data, dict) and data.get("error")):
        err = data.get("error", {}) if isinstance(data, dict) else {}
        sys.exit(f"\nMeta answered with an error: {err.get('message', data)}\n"
                 "Check the step of META_SETUP.md for this part and try again.")
    return data


def save_env(values):
    lines = ENV_FILE.read_text(encoding="utf-8").splitlines() if ENV_FILE.exists() else []
    lines = [l for l in lines if l.split("=", 1)[0].strip() not in values]
    lines += [f"{k}={v}" for k, v in values.items()]
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Saved to {ENV_FILE.name} (it is in .gitignore, never committed).")


def send_to_github(values):
    gh = shutil.which("gh") or (GH_FALLBACK if os.path.exists(GH_FALLBACK) else None)
    if not gh:
        print("gh CLI not found: add the secrets by hand (META_SETUP.md, step 6).")
        return
    for name, value in values.items():
        # value goes through stdin, never on the command line
        done = subprocess.run([gh, "secret", "set", name], input=value, text=True, cwd=BASE_DIR,
                              capture_output=True)
        print(f"  {name}: {'OK' if done.returncode == 0 else 'FAILED - ' + done.stderr.strip()[:200]}")


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        from dotenv import load_dotenv
        load_dotenv(ENV_FILE)
    except ImportError:
        pass
    print(f"Meta token helper (Graph API {GRAPH_VERSION})\n")
    app_id = ask("App ID", default=os.getenv("META_APP_ID", ""))
    app_secret = ask("App secret (hidden)", secret=True, default=os.getenv("META_APP_SECRET", ""))
    short_token = ask("User token from the Graph API Explorer (hidden)", secret=True)
    if not (app_id and app_secret and short_token):
        sys.exit("App ID, app secret and token are all needed (META_SETUP.md, steps 3-5).")

    long_user = graph_get("oauth/access_token", params={
        "grant_type": "fb_exchange_token", "client_id": app_id,
        "client_secret": app_secret, "fb_exchange_token": short_token})["access_token"]
    print("\n1. Long-lived user token: OK")

    granted = {p["permission"] for p in graph_get("me/permissions", long_user).get("data", [])
               if p.get("status") == "granted"}
    missing = [p for p in NEEDED if p not in granted]
    print("2. Permissions: " + ("all granted" if not missing else f"MISSING {', '.join(missing)} "
                                "(add them in the Explorer and generate the token again)"))

    pages = graph_get("me/accounts", long_user, {
        "fields": "id,name,access_token,instagram_business_account{id,username}"}).get("data", [])
    if not pages:
        sys.exit("No Facebook Page found for this user. Create one / select it when generating the token.")
    for i, page in enumerate(pages, 1):
        ig = page.get("instagram_business_account") or {}
        print(f"   [{i}] {page['name']}  (Instagram: {'@' + ig['username'] if ig.get('username') else 'not linked'})")
    choice = 1 if len(pages) == 1 else int(ask("Which Page posts the Reels? number", default="1"))
    page = pages[choice - 1]
    ig = page.get("instagram_business_account") or {}

    debug = graph_get("debug_token", f"{app_id}|{app_secret}", {"input_token": page["access_token"]}).get("data", {})
    expires = debug.get("expires_at", -1)
    print("3. Page token: " + ("never expires" if expires == 0 else
                               f"expires at {expires} (the token was not long-lived: redo step 5)"))

    values = {"META_PAGE_ID": page["id"], "META_PAGE_TOKEN": page["access_token"]}
    if ig.get("id"):
        values["IG_USER_ID"] = ig["id"]
    else:
        print("   Instagram is not linked to this Page: only Facebook Reels will be posted "
              "(META_SETUP.md, step 2 links it).")

    print("\nYour secrets:")
    for k, v in values.items():
        print(f"  {k} = {v}")
    if ask("\nSave them to .env for local runs? (y/N)").lower().startswith("y"):
        save_env(values)
    if ask("Send them to the GitHub repository secrets with gh? (y/N)").lower().startswith("y"):
        send_to_github(values)
    print("\nDone. Test without posting:  python cross_poster.py --check")


if __name__ == "__main__":
    main()
