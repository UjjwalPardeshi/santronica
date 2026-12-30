#!/usr/bin/env python3
"""Tell IndexNow search engines (Bing, Yandex, Naver, Seznam, Yep) that the home page changed.

  python3 tools/indexnow.py            wait until the live site serves the key, then submit
  python3 tools/indexnow.py --dry-run  print what would be sent, send nothing

.github/workflows/indexnow.yml runs it after every successful production deploy. Google does not
use IndexNow: it reads sitemap.xml (and Search Console).

The key is the 32-hex-character file at the repository root (<key>.txt holding only the key); it
is public by design, it only proves the submitter controls the site. Only the canonical URL is
submitted: the site is one page, and the #sections are not separate URLs.
"""
import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOST = "santronica.com"
PAGE = f"https://{HOST}/"
ENDPOINT = "https://api.indexnow.org/indexnow"
KEY_FILE = re.compile(r"^([0-9a-f]{32})\.txt$")
USER_AGENT = "santronica-indexnow/1.0"
ATTEMPTS = 3


class Problem(Exception):
    pass


def find_key(root):
    keys = [m.group(1) for m in (KEY_FILE.match(p.name) for p in Path(root).iterdir()) if m]
    if len(keys) != 1:
        raise Problem(f"want exactly one IndexNow key file (32 hex characters + .txt) in {root}, found {keys}")
    key = keys[0]
    if (Path(root) / f"{key}.txt").read_text(encoding="utf-8").strip() != key:
        raise Problem(f"{key}.txt must contain only its key")
    return key


def payload(key):
    return {"host": HOST, "key": key, "keyLocation": f"{PAGE}{key}.txt", "urlList": [PAGE]}


def wait_for_key(key, urlopen=urllib.request.urlopen, sleep=time.sleep, tries=18, pause=10):
    """Return once the live site serves the key file (a deploy can take a moment to reach the domain)."""
    url = f"{PAGE}{key}.txt"
    for attempt in range(1, tries + 1):
        try:
            with urlopen(urllib.request.Request(url, headers={"User-Agent": USER_AGENT}), timeout=20) as r:
                if r.status == 200 and r.read().decode("utf-8", "replace").strip() == key:
                    return
        except (urllib.error.URLError, OSError):
            pass
        if attempt < tries:
            sleep(pause)
    raise Problem(f"{url} did not serve the key after {tries} tries")


def submit(key, urlopen=urllib.request.urlopen, sleep=time.sleep):
    """POST the page to IndexNow. Returns the HTTP status (200/202 accepted, 429 rate-limited)."""
    body = json.dumps(payload(key)).encode("utf-8")
    last = None
    for attempt in range(1, ATTEMPTS + 1):
        req = urllib.request.Request(ENDPOINT, data=body, method="POST", headers={
            "Content-Type": "application/json; charset=utf-8", "User-Agent": USER_AGENT})
        try:
            with urlopen(req, timeout=30) as r:
                return r.status
        except urllib.error.HTTPError as e:
            if e.code == 429:
                return 429
            if e.code < 500:
                raise Problem(f"IndexNow refused the submission: HTTP {e.code} {e.read()[:200]!r}") from e
            last = f"HTTP {e.code}"
        except (urllib.error.URLError, OSError) as e:
            last = str(e)
        if attempt < ATTEMPTS:
            sleep(15 * attempt)
    raise Problem(f"IndexNow unreachable after {ATTEMPTS} attempts: {last}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="print the request, send nothing")
    args = ap.parse_args()
    try:
        key = find_key(ROOT)
        if args.dry_run:
            print(f"POST {ENDPOINT}\n{json.dumps(payload(key), indent=2)}")
            return 0
        wait_for_key(key)
        status = submit(key)
    except Problem as e:
        print(f"::error title=indexnow::{e}")
        return 1
    if status == 429:
        print("::warning title=indexnow::IndexNow is rate-limiting submissions (HTTP 429); try again later")
    else:
        print(f"IndexNow accepted {PAGE} (HTTP {status})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
