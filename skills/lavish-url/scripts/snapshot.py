#!/usr/bin/env python3
"""Build a local, annotatable HTML copy from an already exported DOM."""

import argparse
import datetime as dt
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))  # works under `python3 -I` too
from review_build import build


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--url",
        required=True,
        help="Original public or local HTTP(S) URL without secrets",
    )
    p.add_argument(
        "--dom",
        type=Path,
        required=True,
        help="Reviewed UTF-8 HTML exported after rendering",
    )
    p.add_argument("--size", required=True, help="Captured viewport, e.g. 390x844")
    p.add_argument("--mobile", action="store_true")
    p.add_argument(
        "--out-dir",
        type=Path,
        required=True,
        help="A new private directory for this round",
    )
    a = p.parse_args()
    u = urlsplit(a.url)
    if (
        u.scheme not in ("http", "https")
        or not u.hostname
        or u.username is not None
        or u.query
        or u.fragment
        or re.search(r"[\s\\\x00-\x1f]", a.url)
    ):
        p.error("Use a clean http(s) URL. No credentials, query or fragment.")
    if not re.fullmatch(r"[1-9]\d{1,4}x[1-9]\d{1,4}", a.size):
        p.error("Expected viewport WIDTHxHEIGHT")
    if not a.dom.is_file() or a.dom.stat().st_size > 16 * 1024 * 1024:
        p.error("Expected a regular HTML file up to 16 MiB")
    dom = a.dom.read_text(encoding="utf-8")
    if not re.search(r"<html(?:\s|>)", dom, re.I) or not re.search(
        r"</html\s*>", dom, re.I
    ):
        p.error("Export a complete document, not a partial snippet")
    dest = a.out_dir.absolute()
    if dest.exists() or dest.is_symlink():
        p.error("Destination must be new")
    dest.mkdir(mode=0o700, parents=True)
    assets = Path(__file__).resolve().parents[1] / "assets" / "lavish"
    page = dest / "review.html"
    meta = dest / "review.json"
    with tempfile.TemporaryDirectory() as tmp:
        capture = Path(tmp) / "dom.json"
        capture.write_text(
            json.dumps({"html": dom, "url": a.url, "baseURI": a.url}), encoding="utf-8"
        )
        build(
            [
                "--capture",
                str(capture),
                "--url",
                a.url,
                "--skill-dir",
                str(assets),
                "--viewport",
                "mobile" if a.mobile else "desktop",
                "--viewport-size",
                a.size,
                "--captured-at",
                dt.datetime.now(dt.timezone.utc).isoformat(),
                "--out",
                str(page),
                "--meta-out",
                str(meta),
            ]
        )
    print(
        json.dumps(
            {"snapshot": str(page), "metadata": str(meta), "listener": False},
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
