import json
import runpy
import unittest
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

import requests

SCRIPT = Path(__file__).resolve().parents[1] / ".github/scripts/source_status.py"
STATUS_SCRIPT = runpy.run_path(str(SCRIPT))
STATUS = STATUS_SCRIPT["Status"]
PROBE = STATUS_SCRIPT["probe"]


def response(html="", *, status=200, headers=None, prefix=b""):
    result = MagicMock(spec=requests.Response)
    result.status_code = status
    result.headers = headers or {}
    result.is_redirect = 300 <= status < 400 and "Location" in result.headers
    result.text = html
    result.iter_content.return_value = iter([prefix])
    result.__enter__.return_value = result
    if status >= 400:
        result.raise_for_status.side_effect = requests.HTTPError(response=result)
    return result


class SourceStatusTests(unittest.TestCase):
    def test_three_states_include_homepage_and_playlist_failures(self):
        home = response('<a href="/123-1-2">最新一集</a>')
        episode = response(
            '<h1 class="entry-title">測試</h1>'
            '<iframe src="/_player?url=https://cdn.example/master.m3u8"></iframe>'
        )
        cases = (
            ([response(headers={"cf-mitigated": "challenge"})], STATUS.UNREACHABLE, "Cloudflare"),
            ([response(status=503)], STATUS.UNREACHABLE, "HTTP 503"),
            ([requests.ConnectionError()], STATUS.UNREACHABLE, "ConnectionError"),
            (
                [response(status=301, headers={"Location": "https://other.example/"})],
                STATUS.UNREACHABLE,
                "跨站轉址",
            ),
            ([response("<p>沒有集數</p>")], STATUS.PARSE_FAILED, "找不到單集連結"),
            ([home, response("<p>沒有播放器</p>")], STATUS.PARSE_FAILED, "解析播放器"),
            ([home, episode, response(status=404)], STATUS.PARSE_FAILED, "HTTP 404"),
            (
                [home, episode, response(prefix=b"<html>Access denied</html>")],
                STATUS.PARSE_FAILED,
                "不是 HLS 播放清單",
            ),
            (
                [
                    home,
                    episode,
                    response(prefix=b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1000\nvariant.m3u8"),
                ],
                STATUS.HEALTHY,
                "HLS HTTP 200",
            ),
        )
        for responses, expected, description in cases:
            with self.subTest(description=description):
                with patch("requests.Session.request", side_effect=responses) as request:
                    status, detail = PROBE("anime1.cc")
                self.assertEqual(status, expected)
                self.assertIn(description, detail)
                self.assertEqual(request.call_count, len(responses))
                if len(responses) == 3:
                    playlist_request = request.call_args
                    self.assertEqual(
                        playlist_request.args, ("GET", "https://cdn.example/master.m3u8")
                    )
                    self.assertTrue(playlist_request.kwargs["stream"])
                    self.assertEqual(
                        playlist_request.kwargs["headers"]["Referer"], "https://anime1.cc/123-1-2"
                    )

    def test_check_reads_only_one_listing_episode_player_and_playlist(self):
        responses = [
            response(
                '<a href="https://other.example/203-10000001">外站</a><a href="/203/">作品</a>'
            ),
            response('<a href="/203-10000001#other">新集</a><a href="/203/page/2">下一頁</a>'),
            response('<h1 class="entry-title">新集</h1><iframe src="/_player_x_/203"></iframe>'),
            response('<video><source src="https://cdn.example/media.m3u8"></video>'),
            response(prefix=b"#EXTM3U\r\n#EXTINF:5.0,\r\nsegment.ts\r\n"),
        ]
        with patch("requests.Session.request", side_effect=responses) as request:
            self.assertEqual(PROBE("anime1.one")[0], STATUS.HEALTHY)

        self.assertEqual(
            [call.args[1] for call in request.call_args_list],
            [
                "https://anime1.one/",
                "https://anime1.one/203/",
                "https://anime1.one/203-10000001",
                "https://anime1.one/_player_x_/203",
                "https://cdn.example/media.m3u8",
            ],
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
            "anime1.one": (STATUS.HEALTHY, "HTTP 200"),
            "anime1.cc": (STATUS.PARSE_FAILED, "解析播放器"),
            "anime1.in": (STATUS.UNREACHABLE, "HTTP 503"),
        }
        with TemporaryDirectory() as directory:
            output = Path(directory)
            github_output = output / "github-output"
            with (
                patch.dict("os.environ", {"GITHUB_OUTPUT": str(github_output)}),
                patch.dict(main.__globals__, {"probe": results.__getitem__}),
                patch("sys.stdout", new_callable=StringIO) as stdout,
            ):
                main(output)
            for host, (status, _) in results.items():
                self.assertIn(
                    f"<title>{status}</title>", (output / f"{host}.svg").read_text(encoding="utf-8")
                )
            self.assertIn("最近檢查", (output / "checked-at.svg").read_text(encoding="utf-8"))
            self.assertIn("anime1.in: 無法連線 (HTTP 503)", stdout.getvalue())
            raw = github_output.read_text(encoding="utf-8").removeprefix("health=")
            self.assertEqual(
                json.loads(raw), {"anime1.one": True, "anime1.cc": False, "anime1.in": False}
            )
