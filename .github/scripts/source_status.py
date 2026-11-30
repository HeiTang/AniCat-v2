"""Generate dated GitHub Pages badges from read-only homepage checks."""

import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from xml.sax.saxutils import escape

SOURCES = ("anime1.one", "anime1.cc", "anime1.in", "anime1.pw")
TAIPEI = timezone(timedelta(hours=8))
GREEN = "#237142"
RED = "#a62626"


def probe(host: str) -> tuple[bool, str]:
    request = Request(f"https://{host}/", headers={"User-Agent": "AniCat-Source-Status"})
    try:
        with urlopen(request, timeout=35) as response:
            if response.headers.get("cf-mitigated") == "challenge":
                return False, "Cloudflare 驗證"
            if urlsplit(response.url).hostname not in {host, f"www.{host}"}:
                return False, "跨站轉址"
            return 200 <= response.status < 300, f"HTTP {response.status}"
    except HTTPError as error:
        with error:
            return False, f"HTTP {error.code}"
    except (OSError, HTTPException):
        return False, "連線失敗"


def badge(label: str, background: str, *, width: int = 52, foreground: str = "#fff") -> str:
    caption = escape(label)
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="20"
     role="img" aria-label="{caption}">
  <title>{caption}</title>
  <rect width="{width}" height="20" rx="4" fill="{background}"/>
  <text x="{width // 2}" y="14" fill="{foreground}" text-anchor="middle"
        font-family="system-ui,sans-serif" font-size="12">{caption}</text>
</svg>
"""


def main(output: Path) -> None:
    output.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=len(SOURCES)) as executor:
        results = list(executor.map(probe, SOURCES))
    checked_at = datetime.now(TAIPEI).strftime("%Y-%m-%d %H:%M")
    for host, (reachable, detail) in zip(SOURCES, results, strict=True):
        label, color = ("正常", GREEN) if reachable else ("異常", RED)
        print(f"{host}: {label} ({detail}) · {checked_at} UTC+8")
        (output / f"{host}.svg").write_text(badge(label, color), encoding="utf-8")

    (output / "anime1.me.svg").write_text(badge("停運", "#6e7781"), encoding="utf-8")
    timestamp = badge(f"最近檢查 {checked_at}（台灣）", "#eaeef2", width=226, foreground="#24292f")
    (output / "checked-at.svg").write_text(timestamp, encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
