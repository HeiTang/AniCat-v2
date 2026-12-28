"""Check each active source through AniCat's HLS manifest validation."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from html.parser import HTMLParser
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urljoin, urlsplit
from xml.sax.saxutils import escape

if TYPE_CHECKING:
    from anicat.client import Anime1Client

TAIPEI = timezone(timedelta(hours=8))
WEBSITE = Path(__file__).resolve().parents[2] / "website/index.html"
# A wall-clock limit is needed because HTTP read timeouts apply between reads.
PROBE_TIMEOUT_SECONDS = 360


class Status(StrEnum):
    HEALTHY = "正常"
    PARSE_FAILED = "解析失敗"
    UNREACHABLE = "無法連線"
    UNAVAILABLE = "異常"
    RETIRED = "停運"


COLORS = {
    Status.HEALTHY: "#237142",
    Status.PARSE_FAILED: "#925000",
    Status.UNREACHABLE: "#a62626",
    Status.UNAVAILABLE: "#925000",
    Status.RETIRED: "#6e7781",
}
STATIC_RESULTS = {
    "unavailable": (Status.UNAVAILABLE, "目前轉往其他站，直連 MP4 已失效"),
    "retired": (Status.RETIRED, "已公告停運"),
}


def read_sources(index: Path) -> dict[str, str]:
    """Use the public status table as the source roster."""
    from anicat.extractor import parse_html
    from anicat.urls import source_kind

    sources: dict[str, str] = {}
    for row in parse_html(index.read_text(encoding="utf-8")).select(
        "#sources tr[data-source-check]"
    ):
        heading = row.select_one("th[scope=row]")
        host = heading.get_text(strip=True) if heading else ""
        mode = row.get("data-source-check")
        url = f"https://{host}/"
        if (
            host in sources
            or urlsplit(url).hostname != host
            or not source_kind(url)
            or not isinstance(mode, str)
            or (mode != "hls" and mode not in STATIC_RESULTS)
        ):
            raise ValueError(f"Invalid source status row: {host!r}, {mode!r}")
        sources[host] = mode
    if "hls" not in sources.values():
        raise ValueError("The status table has no active HLS sources")
    return sources


def on_source(url: str, host: str) -> bool:
    target = urlsplit(url)
    return target.scheme == "https" and target.netloc in {host, f"www.{host}"}


def site_page(client: Anime1Client, url: str, host: str) -> tuple[str, str]:
    """Fetch source HTML, following at most one HTTPS redirect within the site."""
    from anicat.errors import FetchError

    for _ in range(2):
        if not on_source(url, host):
            raise FetchError("跨站轉址")
        with client.request("GET", url, allow_redirects=False) as response:
            if response.headers.get("cf-mitigated") == "challenge":
                raise FetchError("Cloudflare 驗證")
            if response.is_redirect:
                url = urljoin(url, response.headers["Location"])
                continue
            if not 200 <= response.status_code < 300:
                raise FetchError(f"HTTP {response.status_code}")
            return response.text, url
    raise FetchError("轉址次數超出限制")


def listing_links(html: str, base_url: str, host: str) -> tuple[str | None, str | None]:
    """Pick the first episode and series links in the site's listing order."""
    from anicat.extractor import parse_html
    from anicat.urls import canonicalize_anime1_one_url, is_episode_url, is_season_url

    season_url = None
    for anchor in parse_html(html).select("a[href]"):
        href = anchor.get("href")
        if not isinstance(href, str):
            continue
        try:
            candidate = urljoin(base_url, href).split("#", 1)[0]
            if not on_source(candidate, host):
                continue
            if is_episode_url(candidate):
                return canonicalize_anime1_one_url(candidate), season_url
            if season_url is None and is_season_url(candidate):
                season_url = canonicalize_anime1_one_url(candidate)
        except ValueError:
            continue
    return None, season_url


def failure_detail(error: Exception) -> str:
    import requests

    from anicat.errors import DownloadError, FetchError, ParseError

    cause = error.__cause__ if error.__cause__ is not None else error
    if isinstance(cause, requests.RequestException) and cause.response is not None:
        with cause.response as response:
            if response.headers.get("cf-mitigated") == "challenge":
                return "Cloudflare 驗證"
            return f"HTTP {response.status_code}"
    if isinstance(error, (DownloadError, FetchError, ParseError)) and error.__cause__ is None:
        # The downloader appends the playlist URL, which can contain a signed token.
        return str(error).split(": ", 1)[0]
    return type(cause).__name__


def probe(host: str) -> tuple[Status, str]:
    from anicat.client import Anime1Client
    from anicat.constants import DEFAULT_READ_TIMEOUT
    from anicat.extractor import Anime1Extractor
    from anicat.hls_downloader import _validate_hls_sources

    with Anime1Client(timeout=(8, 12), retries=0) as client:
        client.session.max_redirects = 2
        try:
            homepage, home_url = site_page(client, f"https://{host}/", host)
        except Exception as error:
            return Status.UNREACHABLE, failure_detail(error)

        stage = "選集"
        try:
            episode_url, season_url = listing_links(homepage, home_url, host)
            if episode_url is None and season_url is not None:
                listing, listing_url = site_page(client, season_url, host)
                episode_url, _ = listing_links(listing, listing_url, host)
            if episode_url is None:
                return Status.PARSE_FAILED, "找不到單集連結"

            stage = "解析播放器"
            episode = Anime1Extractor(client).episode(episode_url)

            stage = "驗證播放清單"
            manifest = _validate_hls_sources(
                episode.stream_url, episode, timeout=DEFAULT_READ_TIMEOUT
            )
            return Status.HEALTHY, f"HLS 媒體播放清單已驗證（{manifest.segment_count} 段）"
        except Exception as error:
            return Status.PARSE_FAILED, f"{stage}：{failure_detail(error)}"


def run_probe(host: str) -> tuple[Status, str]:
    try:
        completed = subprocess.run(
            [sys.executable, __file__, "--probe", host],
            check=True,
            stdout=subprocess.PIPE,
            text=True,
            timeout=PROBE_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return Status.UNREACHABLE, f"整站檢查超過 {PROBE_TIMEOUT_SECONDS} 秒"
    status, detail = json.loads(completed.stdout)
    return Status(status), detail


def probe_with_retry(host: str) -> tuple[Status, str]:
    status, detail = run_probe(host)
    if status == Status.HEALTHY:
        return status, detail
    print(f"{host}: {status} ({detail}) · 再檢查一次")
    return run_probe(host)


def badge(label: str, background: str, *, width: int = 68, foreground: str = "#fff") -> str:
    caption = escape(label)
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="20"
     role="img" aria-label="{caption}">
  <title>{caption}</title>
  <rect width="{width}" height="20" rx="4" fill="{background}"/>
  <text x="{width // 2}" y="14" fill="{foreground}" text-anchor="middle"
        font-family="system-ui,sans-serif" font-size="12">{caption}</text>
</svg>
"""


class BadgeImages(HTMLParser):
    """Read local status badge filenames without loading AniCat or its dependencies."""

    def __init__(self) -> None:
        super().__init__()
        self.modes: dict[str, str] = {}
        self.row_mode = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "tr":
            self.row_mode = dict(attrs).get("data-source-check") or ""
        if tag == "img" and (src := dict(attrs).get("src")):
            path = Path(src)
            if path.parent == Path("status") and path.suffix == ".svg":
                self.modes[path.name] = self.row_mode

    def handle_endtag(self, tag: str) -> None:
        if tag == "tr":
            self.row_mode = ""


def write_fallback(output: Path) -> None:
    images = BadgeImages()
    images.feed(WEBSITE.read_text(encoding="utf-8"))
    images.close()
    checked_at = datetime.now(TAIPEI).strftime("%Y-%m-%d %H:%M")
    output.mkdir(parents=True, exist_ok=True)
    for name, mode in images.modes.items():
        if name == "checked-at.svg":
            continue
        label, color = "檢查失敗", "#a62626"
        if mode in STATIC_RESULTS:
            status, _ = STATIC_RESULTS[mode]
            label, color = status, COLORS[status]
        (output / name).write_text(badge(label, color), encoding="utf-8")
    timestamp = badge(f"檢查失敗 {checked_at}（台灣）", "#a62626", width=226)
    (output / "checked-at.svg").write_text(timestamp, encoding="utf-8")


def main(output: Path) -> None:
    sources = read_sources(WEBSITE)
    active = [host for host, mode in sources.items() if mode == "hls"]
    output.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=len(active)) as executor:
        results = dict(zip(active, executor.map(probe_with_retry, active), strict=True))
    checked_at = datetime.now(TAIPEI).strftime("%Y-%m-%d %H:%M")
    for host, mode in sources.items():
        status, detail = results[host] if mode == "hls" else STATIC_RESULTS[mode]
        print(f"{host}: {status} ({detail}) · {checked_at} UTC+8")
        (output / f"{host}.svg").write_text(badge(status, COLORS[status]), encoding="utf-8")

    timestamp = badge(f"最近檢查 {checked_at}（台灣）", "#eaeef2", width=226, foreground="#24292f")
    (output / "checked-at.svg").write_text(timestamp, encoding="utf-8")

    if github_output := os.environ.get("GITHUB_OUTPUT"):
        health = {
            host: {"status": status, "detail": detail} for host, (status, detail) in results.items()
        }
        with Path(github_output).open("a", encoding="utf-8") as file:
            print(f"health={json.dumps(health, separators=(',', ':'))}", file=file)


if __name__ == "__main__":
    if sys.argv[1] == "--fallback":
        write_fallback(Path(sys.argv[2]))
    elif sys.argv[1] == "--probe":
        print(json.dumps(probe(sys.argv[2])))
    else:
        main(Path(sys.argv[1]))
