"""
Search mangadot.net for "Blue Lock", find chapter 1, and download all of its images.

Usage:
    python blue_lock_ch1.py
"""

import os
import uuid
import time
import hmac
import hashlib
import re
from urllib.parse import quote, urljoin

import requests

BASE = "https://mangadot.net"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Referer": BASE + "/",
}
OUT_DIR = "./blue_lock_ch1"


def sanitize(name: str) -> str:
    """Make a string safe to use as a filename."""
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("_") or "image"


def search_manga(query: str) -> dict:
    """Hit /api/search?search=<q> and return the first match."""
    url = f"{BASE}/api/search?search={quote(query)}"
    print(f"[search] GET {url}")
    r = requests.get(url, headers=HEADERS, timeout=30)
    r.raise_for_status()
    data = r.json()
    manga_list = data.get("manga_list") or []
    if not manga_list:
        raise SystemExit(f"No manga found for query: {query!r}")
    first = manga_list[0]
    print(f"[search] {len(manga_list)} results — top match: "
          f"#{first['id']} {first['title']!r}")
    return first


def list_chapters(manga_id: int) -> list[dict]:
    """Fetch the chapters list for a manga."""
    url = f"{BASE}/api/manga/{manga_id}/chapters/list"
    print(f"[chapters] GET {url}")
    r = requests.get(url, headers=HEADERS, timeout=30)
    r.raise_for_status()
    return r.json()


def find_chapter(chapters: list[dict], target_number) -> dict:
    """
    Pick the first chapter matching `target_number`.
    Prefers `source == 'user'` (no token required) when multiple versions exist.
    """
    matches = [c for c in chapters
               if float(c.get("chapter_number") or -1) == float(target_number)]
    if not matches:
        available = sorted({c.get("chapter_number") for c in chapters})
        raise SystemExit(
            f"No chapter {target_number} found. Available numbers: {available[:20]}..."
        )
    # Prefer user-sourced chapters so we skip the token dance.
    matches.sort(key=lambda c: 0 if c.get("source") == "user" else 1)
    pick = matches[0]
    print(f"[chapters] picked chapter {target_number} id={pick['id']} "
          f"source={pick.get('source')!r} group={pick.get('group_name')!r} "
          f"pages={pick.get('page_count')}")
    return pick


def get_token(chapter_id: int, kind: str) -> dict:
    """
    kind is 'chapter' or 'upload' — matches the `type` query param.
    Returns {'page_token': str, 'signing_key': str}.
    Empty strings mean the endpoint is unprotected.
    """
    url = f"{BASE}/api/token/generate?chapter_id={chapter_id}&type={kind}"
    print(f"[token] GET {url}")
    r = requests.get(url, headers=HEADERS, timeout=30)
    r.raise_for_status()
    tok = r.json()
    print(f"[token] page_token={'<set>' if tok.get('page_token') else '<empty>'} "
          f"signing_key={'<set>' if tok.get('signing_key') else '<empty>'}")
    return tok


def fetch_images(chapter_id: int, source: str) -> dict:
    """
    Fetch the image manifest for a chapter.

    - If `source == 'user'`, hits /api/uploads/{id}/images (no token).
    - Otherwise hits /api/chapters/{id}/images, gated by the HMAC token flow.
    """
    if source == "user":
        url = f"{BASE}/api/uploads/{chapter_id}/images"
        print(f"[images] GET {url}")
        r = requests.get(url, headers=HEADERS, timeout=30)
        r.raise_for_status()
        return r.json()

    # Official chapter — needs the signed-token flow.
    token = get_token(chapter_id, kind="chapter")
    if not (token.get("page_token") or token.get("signing_key")):
        # Server returned empty strings — chapter is effectively unprotected.
        print("[images] token is empty, fetching without signature headers")
        url = f"{BASE}/api/chapters/{chapter_id}/images"
        r = requests.get(url, headers=HEADERS, timeout=30)
        r.raise_for_status()
        return r.json()

    url = f"{BASE}/api/chapters/{chapter_id}/images"
    nonce = str(uuid.uuid4())
    ts = str(int(time.time()))
    payload = f"{nonce}|{ts}|{url}"
    sig = hmac.new(
        token["signing_key"].encode(),
        payload.encode(),
        hashlib.sha256,
    ).hexdigest()

    headers = {
        **HEADERS,
        "X-Page-Token": token["page_token"],
        "X-Nonce": nonce,
        "X-Timestamp": ts,
        "X-Signature": sig,
    }
    print(f"[images] GET {url} (signed)")
    r = requests.get(url, headers=headers, timeout=30)
    r.raise_for_status()
    return r.json()


def download_image(rel_url: str, out_path: str) -> None:
    """Download a single image. URL is relative to BASE."""
    abs_url = urljoin(BASE + "/", rel_url.lstrip("/"))
    print(f"[download] {abs_url} -> {out_path}")
    r = requests.get(abs_url, headers=HEADERS, timeout=60, stream=True)
    r.raise_for_status()
    with open(out_path, "wb") as f:
        for chunk in r.iter_content(8192):
            f.write(chunk)


def main():
    os.makedirs(OUT_DIR, exist_ok=True)

    # 1. Search for Blue Lock.
    manga = search_manga("Blue Lock")

    # 2. Get chapters and pick chapter 1.
    chapters = list_chapters(manga["id"])
    chapter = find_chapter(chapters, target_number=1)

    # 3. Fetch the image manifest.
    manifest = fetch_images(chapter["id"], chapter.get("source", "user"))
    images = manifest.get("images") or []
    if not images:
        raise SystemExit("No images returned by the API.")

    print(f"\nChapter info: id={manifest.get('chapter', {}).get('id')}, "
          f"title={manifest.get('chapter', {}).get('chapter_title')!r}, "
          f"page_count={manifest.get('chapter', {}).get('page_count')}, "
          f"manga={manifest.get('manga', {}).get('title')!r}\n")

    # 4. Download each page.
    print(f"Downloading {len(images)} pages to {OUT_DIR}\n")
    for idx, img in enumerate(images, 1):
        filename = img.get("filename") or f"{idx:03d}.webp"
        out_path = os.path.join(OUT_DIR, f"{idx:03d}_{sanitize(filename)}")
        download_image(img["url"], out_path)

    print(f"\nDone. {len(images)} images saved to {OUT_DIR}.")


if __name__ == "__main__":
    main()