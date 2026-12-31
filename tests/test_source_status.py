import json
import re
import runpy
import subprocess
import sys
import unittest
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, Mock, patch

import requests

from anicat.errors import DownloadError, FetchError, ParseError

SCRIPT = Path(__file__).resolve().parents[1] / ".github/scripts/source_status.py"
STATUS_SCRIPT = runpy.run_path(str(SCRIPT))
STATUS = STATUS_SCRIPT["Status"]
PROBE = STATUS_SCRIPT["probe"]

MASTER = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1000\nvariant.m3u8\n"
MEDIA = "#EXTM3U\n#EXTINF:5.0,\nsegment.ts\n#EXT-X-ENDLIST\n"


def response(text="", *, status=200, headers=None, url=None):
    result = MagicMock(spec=requests.Response)
    result.status_code = status
    result.headers = headers or {}
    result.is_redirect = 300 <= status < 400 and "Location" in result.headers
    result.text = text
    result.url = url
    result.__enter__.return_value = result
    if status >= 400:
        result.raise_for_status.side_effect = requests.HTTPError(response=result)
    return result


class SourceStatusTests(unittest.TestCase):
    def test_homepage_failures_are_unreachable(self):
        cases = (
            ([response(headers={"cf-mitigated": "challenge"})], "Cloudflare"),
            ([response(status=503)], "HTTP 503"),
            ([requests.ConnectionError()], "ConnectionError"),
            (
                [response(status=301, headers={"Location": "https://other.example/"})],
                "跨站轉址",
            ),
        )
        for responses, description in cases:
            with self.subTest(description=description):
                with patch("requests.Session.request", side_effect=responses) as request:
                    status, detail = PROBE("anime1.cc")
                self.assertEqual(status, STATUS.UNREACHABLE)
                self.assertIn(description, detail)
                self.assertEqual(request.call_count, len(responses))

    def test_failure_reports_innermost_exception_type_without_messages(self):
        secret = "https://cdn.example/variant.m3u8?token=private"
        transport = requests.ConnectionError(secret)
        wrapped = OSError(secret)
        wrapped.__cause__ = ConnectionResetError(secret)
        transport.__context__ = wrapped
        with patch("requests.Session.request", side_effect=transport):
            status, detail = PROBE("anime1.cc")
        self.assertEqual(status, STATUS.UNREACHABLE)
        self.assertEqual(
            detail, "首頁：ConnectionError(ConnectionResetError) · 單集 未選定 · 主機 anime1.cc"
        )

    def test_anicat_failure_reports_reason_without_signed_url(self):
        failure_detail = STATUS_SCRIPT["failure_detail"]
        signed_url = "https://cdn.example/variant.m3u8?token=private"
        cases = (
            (DownloadError, "HLS playlist is not complete"),
            (FetchError, "unexpected redirect fetching Anime1 page"),
            (ParseError, "unsupported Anime1 URL"),
        )
        for error_type, reason in cases:
            with self.subTest(error_type=error_type):
                self.assertEqual(
                    failure_detail(error_type(f"{reason}: {signed_url}")),
                    f"{reason}（{error_type.__name__}）",
                )

    def test_follows_master_and_validates_final_media_without_requesting_segments(self):
        home = response('<a href="/123-1-2?episode_token=private">最新一集</a>')
        episode = response(
            '<h1 class="entry-title">測試</h1>'
            '<iframe src="/_player?url=https://cdn.example/master.m3u8"></iframe>'
        )
        variant_url = "https://variant.example/variant.m3u8?signature=private"
        final_url = "https://edge.example/media.m3u8?token=private"
        master = response(MASTER.replace("variant.m3u8", variant_url))
        cases = (
            (
                response(status=404, url=final_url),
                STATUS.PARSE_FAILED,
                "驗證播放清單：HTTP 404（HTTPError） · 單集 /123-1-2 · 主機 edge.example",
            ),
            (
                response(MEDIA.removesuffix("#EXT-X-ENDLIST\n")),
                STATUS.PARSE_FAILED,
                "驗證播放清單：HLS playlist is not complete · HTTP 200（DownloadError）"
                " · 單集 /123-1-2 · 主機 variant.example",
            ),
            (
                response(MEDIA, url=final_url),
                STATUS.HEALTHY,
                "HLS 媒體播放清單已驗證（1 段） · 主機 edge.example",
            ),
        )
        for variant, expected, description in cases:
            with self.subTest(description=description):
                with patch(
                    "requests.Session.request",
                    side_effect=[home, episode, master, variant],
                ) as request:
                    status, detail = PROBE("anime1.cc")
                self.assertEqual(status, expected)
                self.assertEqual(detail, description)
                self.assertNotRegex(detail, r"https?://|\?|private|\.m3u8")
                self.assertEqual(
                    [call.kwargs.get("url") or call.args[1] for call in request.call_args_list],
                    [
                        "https://anime1.cc/",
                        "https://anime1.cc/123-1-2?episode_token=private",
                        "https://cdn.example/master.m3u8",
                        variant_url,
                    ],
                )
                for playlist in request.call_args_list[2:]:
                    self.assertEqual(playlist.kwargs["timeout"], (30, 30))
                    self.assertEqual(
                        playlist.kwargs["headers"],
                        {"Referer": "https://anime1.cc/123-1-2?episode_token=private"},
                    )

    def test_one_uses_production_episode_redirect_policy(self):
        responses = [
            response('<a href="/203-10000001">新集</a>'),
            response(status=301, headers={"Location": "/203-10000002"}),
        ]
        with patch("requests.Session.request", side_effect=responses) as request:
            status, detail = PROBE("anime1.one")
        self.assertEqual(status, STATUS.PARSE_FAILED)
        self.assertEqual(
            detail,
            "解析播放器：unexpected redirect fetching Anime1 page · HTTP 301（FetchError）"
            " · 單集 /203-10000001 · 主機 anime1.one",
        )
        self.assertEqual(request.call_count, 2)
        self.assertFalse(request.call_args.kwargs["allow_redirects"])

    def test_player_failure_is_safe_in_logs_and_health_output(self):
        main = STATUS_SCRIPT["main"]
        player_url = "https://anime1.in/_player_x_/203?signature=private"
        home = response('<a href="/show-10000001?token=private">新集</a>')
        episode = response(f'<h1 class="entry-title">新集</h1><iframe src="{player_url}"></iframe>')
        player = response(status=502, url=player_url)
        detail = "解析播放器：HTTP 502（HTTPError） · 單集 /show-10000001 · 主機 anime1.in"
        with TemporaryDirectory() as directory:
            output = Path(directory)
            github_output = output / "github-output"
            with (
                patch.dict("os.environ", {"GITHUB_OUTPUT": str(github_output)}),
                patch.dict(
                    main.__globals__, {"read_sources": Mock(return_value={"anime1.in": "hls"})}
                ),
                patch("time.sleep"),
                patch("sys.stdout", new_callable=StringIO) as stdout,
                patch("requests.Session.request", side_effect=[home, episode, player] * 2),
            ):
                main(output)
            log = stdout.getvalue()
            raw = github_output.read_text(encoding="utf-8").removeprefix("health=")
        self.assertEqual(log.count(detail), 2)
        self.assertEqual(
            json.loads(raw), {"anime1.in": {"status": STATUS.PARSE_FAILED, "detail": detail}}
        )
        self.assertNotRegex(log + raw, r"https?://|\?|private|signature|token")

    def test_check_reads_only_one_listing(self):
        responses = [
            response(
                '<a href="https://other.example/203-10000001">外站</a><a href="/203/">作品</a>'
            ),
            response('<a href="/203-10000001#other">新集</a><a href="/203/page/2">下一頁</a>'),
            response('<h1 class="entry-title">新集</h1><iframe src="/_player_x_/203"></iframe>'),
            response('<video><source src="https://cdn.example/media.m3u8"></video>'),
            response(MEDIA),
        ]
        with patch("requests.Session.request", side_effect=responses) as request:
            self.assertEqual(PROBE("anime1.one")[0], STATUS.HEALTHY)

        self.assertEqual(
            [call.kwargs.get("url") or call.args[1] for call in request.call_args_list],
            [
                "https://anime1.one/",
                "https://anime1.one/203/",
                "https://anime1.one/203-10000001",
                "https://anime1.one/_player_x_/203",
                "https://cdn.example/media.m3u8",
            ],
        )

    def test_retries_an_entire_probe_when_the_playlist_fails(self):
        home = response('<a href="/123-1-2">最新一集</a>')
        episode = response(
            '<h1 class="entry-title">測試</h1>'
            '<iframe src="/_player?url=https://cdn.example/master.m3u8"></iframe>'
        )
        retry = STATUS_SCRIPT["probe_with_retry"]
        cases = (
            (requests.ReadTimeout(), response(MEDIA), STATUS.HEALTHY, "1 段"),
            (response(status=502), response(MEDIA), STATUS.HEALTHY, "1 段"),
            (response(status=502), response(status=502), STATUS.PARSE_FAILED, "HTTP 502"),
        )
        for first_variant, second_variant, expected, description in cases:
            with (
                self.subTest(description=description, expected=expected),
                patch("time.sleep") as sleep,
                patch("sys.stdout", new_callable=StringIO) as stdout,
                patch(
                    "requests.Session.request",
                    side_effect=[
                        home,
                        episode,
                        response(MASTER),
                        first_variant,
                        home,
                        episode,
                        response(MASTER),
                        second_variant,
                    ],
                ) as request,
            ):
                status, detail = retry("anime1.cc")
                self.assertEqual(status, expected)
                self.assertIn(description, detail)
                self.assertIn("30 秒後再檢查一次", stdout.getvalue())
                sleep.assert_called_once_with(30)
                self.assertEqual(
                    [call.kwargs.get("url") or call.args[1] for call in request.call_args_list],
                    [
                        "https://anime1.cc/",
                        "https://anime1.cc/123-1-2",
                        "https://cdn.example/master.m3u8",
                        "https://cdn.example/variant.m3u8",
                    ]
                    * 2,
                )

    def test_status_table_supplies_active_and_static_sources(self):
        sources = STATUS_SCRIPT["read_sources"](STATUS_SCRIPT["WEBSITE"])
        self.assertEqual(sources["anime1.pw"], "unavailable")
        self.assertEqual(sources["anime1.me"], "retired")
        self.assertEqual(
            {host for host, mode in sources.items() if mode == "hls"},
            {"anime1.one", "anime1.cc", "anime1.in"},
        )

    def test_failed_checks_still_publish_badges_and_health_output(self):
        main = STATUS_SCRIPT["main"]
        results = {
            "anime1.one": (STATUS.HEALTHY, "HLS 媒體播放清單已驗證"),
            "anime1.cc": (STATUS.PARSE_FAILED, "解析播放器"),
            "anime1.in": (STATUS.UNREACHABLE, "HTTP 503"),
        }
        probe = Mock(side_effect=results.__getitem__)
        with TemporaryDirectory() as directory:
            output = Path(directory)
            github_output = output / "github-output"
            with (
                patch.dict("os.environ", {"GITHUB_OUTPUT": str(github_output)}),
                patch.dict(main.__globals__, {"probe": probe}),
                patch("time.sleep") as sleep,
                patch("sys.stdout", new_callable=StringIO) as stdout,
            ):
                main(output)
            for host, (status, _) in results.items():
                self.assertIn(
                    f"<title>{status}</title>", (output / f"{host}.svg").read_text(encoding="utf-8")
                )
            self.assertIn("最近檢查", (output / "checked-at.svg").read_text(encoding="utf-8"))
            self.assertIn("anime1.in: 無法連線 (HTTP 503)", stdout.getvalue())
            self.assertCountEqual(
                [call.args[0] for call in probe.call_args_list],
                ["anime1.one", "anime1.cc", "anime1.cc", "anime1.in", "anime1.in"],
            )
            self.assertEqual([call.args for call in sleep.call_args_list], [(30,), (30,)])
            raw = github_output.read_text(encoding="utf-8").removeprefix("health=")
            self.assertEqual(
                json.loads(raw),
                {
                    host: {"status": status, "detail": detail}
                    for host, (status, detail) in results.items()
                },
            )

    def test_fallback_overwrites_partial_badges_without_site_packages(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            (output / "anime1.cc.svg").write_text("partial previous result", encoding="utf-8")
            subprocess.run(
                [sys.executable, "-I", "-S", str(SCRIPT), "--fallback", str(output)], check=True
            )
            index = STATUS_SCRIPT["WEBSITE"].read_text(encoding="utf-8")
            expected = set(re.findall(r'src="status/([^"/]+\.svg)"', index))
            self.assertEqual({path.name for path in output.glob("*.svg")}, expected)
            static_labels = {"anime1.me.svg": "停運", "anime1.pw.svg": "異常"}
            for name in expected - {"checked-at.svg"}:
                label = static_labels.get(name, "檢查失敗")
                self.assertIn(
                    f"<title>{label}</title>", (output / name).read_text(encoding="utf-8")
                )
            self.assertRegex(
                (output / "checked-at.svg").read_text(encoding="utf-8"),
                r"<title>檢查失敗 \d{4}-\d{2}-\d{2} \d{2}:\d{2}（台灣）</title>",
            )
