"""Tell Bing and other IndexNow search engines about the pages in the live sitemap.

Run it after a deploy that adds or changes pages:  python tools/indexnow.py
Protocol: https://www.indexnow.org/documentation
"""
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlsplit

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.indexnow_key import INDEXNOW_KEY  # noqa: E402

SITE = "https://watchnextai-orpin.vercel.app"
HOST = urlsplit(SITE).netloc
KEY_URL = f"{SITE}/{INDEXNOW_KEY}.txt"
SITEMAP_URL = f"{SITE}/sitemap.xml"
ENDPOINT = "https://api.indexnow.org/indexnow"
BATCH_SIZE = 10_000   # the most one request may carry
TIMEOUT = 30


def sitemap_urls(xml):
    """The sitemap's addresses on this site, without repeats."""
    names = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    found = ET.fromstring(xml).iterfind("s:url/s:loc", names)
    urls = ((loc.text or "").strip() for loc in found)
    # IndexNow rejects a submission holding another host's address.
    return list(dict.fromkeys(url for url in urls if urlsplit(url).netloc == HOST))


def main():
    try:
        key_file = requests.get(KEY_URL, timeout=TIMEOUT)
        print(f"Key file {KEY_URL}: {key_file.status_code}")
        if key_file.status_code != 200 or key_file.text.strip() != INDEXNOW_KEY:
            print("The key file is missing or wrong, so nothing was submitted. Deploy first.")
            return 1

        sitemap = requests.get(SITEMAP_URL, timeout=TIMEOUT)
        print(f"Sitemap {SITEMAP_URL}: {sitemap.status_code}")
        sitemap.raise_for_status()
        urls = sitemap_urls(sitemap.content)
        if not urls:
            print("The sitemap has no addresses for this site, so nothing was submitted.")
            return 1

        for start in range(0, len(urls), BATCH_SIZE):
            batch = urls[start:start + BATCH_SIZE]
            response = requests.post(
                ENDPOINT,
                data=json.dumps({"host": HOST, "key": INDEXNOW_KEY, "urlList": batch}),
                headers={"Content-Type": "application/json; charset=utf-8"},
                timeout=TIMEOUT,
            )
            print(f"Submitted {len(batch)} URLs: {response.status_code} {response.reason}")
            # 202 means received, with the key still to be checked.
            if response.status_code not in (200, 202):
                return 1
    except (requests.RequestException, ET.ParseError) as error:
        print(f"Failed: {error}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
