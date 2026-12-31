import itertools
import json
import re
import runpy
import socket
import ssl
import subprocess
import sys
import unittest
from http.client import RemoteDisconnected
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import requests
from requests.adapters import HTTPAdapter
from urllib3.exceptions import ProtocolError

from anicat.errors import DownloadError, FetchError, ParseError

SCRIPT = Path(__file__).resolve().parents[1] / ".github/scripts/source_status.py"
STATUS_SCRIPT = runpy.run_path(str(SCRIPT))
STATUS = STATUS_SCRIPT["Status"]
PROBE = STATUS_SCRIPT["probe"]

MASTER = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1000\nvariant.m3u8\n"
MEDIA = "#EXTM3U\n#EXTINF:5.0,\nsegment.ts\n#EXT-X-ENDLIST\n"
HOME = '<a href="/123-1-2">最新一集</a>'
EPISODE = (
    '<h1 class="entry-title">測試</h1>'
    '<iframe src="/_player?url=https://cdn.example/master.m3u8"></iframe>'
)


def response(text="", *, status=200, headers=None):
    result = requests.Response()
    result.status_code = status
    result.headers.update(headers or {})
    result.encoding = "utf-8"
    result._content = text.encode()
    result._content_consumed = True
    return result


def mock_http(*responses):
    pending = iter(responses)

    def send(request, **kwargs):
        result = next(pending)
        if isinstance(result, Exception):
            raise result
        result.url = request.url
        result.request = request
        return result

    return patch("requests.adapters.HTTPAdapter.send", side_effect=send)


class InterruptedBody(BytesIO):
    def stream(self, *args, **kwargs):
        raise ProtocolError("body interrupted")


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
            ([response(status=302, headers={"Location": "https://[invalid/"})], "無效轉址"),
            (
                [response(status=302, headers={"Location": f"/{index}"}) for index in range(2)],
                "轉址次數超出限制",
            ),
        )
        for responses, description in cases:
            with self.subTest(description=description):
                with mock_http(*responses) as request:
                    status, detail = PROBE("anime1.cc")
                self.assertEqual(status, STATUS.UNREACHABLE)
                self.assertIn(description, detail)
                self.assertEqual(request.call_count, len(responses))

    def test_site_page_rejects_invalid_manual_redirect(self):
        client = Mock()
        client.request.return_value = response(status=302, headers={"Location": "https://[bad/"})
        with self.assertRaisesRegex(STATUS_SCRIPT["AccessError"], "無效轉址"):
            STATUS_SCRIPT["site_page"](client, "https://anime1.cc/", "anime1.cc")

    def test_failure_reports_innermost_exception_type_without_messages(self):
        secret = "https://cdn.example/variant.m3u8?token=private"
        transport = requests.ConnectionError(secret)
        wrapped = OSError(secret)
        wrapped.__cause__ = ConnectionResetError(secret)
        transport.__context__ = wrapped
        with mock_http(transport):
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
        for unsafe in ("cdn.example/signed", "playlist?token=private"):
            self.assertEqual(failure_detail(DownloadError(unsafe)), "DownloadError")

    def test_playlist_validation_keeps_fixed_reasons(self):
        cases = (
            (
                'METHOD=AES-128,URI="key",IV=0xZZ',
                "invalid HLS AES-128 IV; expected 16-byte hexadecimal value",
            ),
            ('METHOD=NONE,URI="key"', "HLS METHOD=NONE must not carry key attributes"),
        )
        for attributes, reason in cases:
            with self.subTest(attributes=attributes):
                playlist = MEDIA.replace("#EXTINF", f"#EXT-X-KEY:{attributes}\n#EXTINF")
                with mock_http(response(HOME), response(EPISODE), response(playlist)):
                    status, detail = PROBE("anime1.cc")
                self.assertEqual(status, STATUS.PARSE_FAILED)
                self.assertIn(f"{reason} · HTTP 200（DownloadError）", detail)

    def test_redirect_connection_failure_reports_host_without_previous_status(self):
        target = "https://cdn_1.example/media.m3u8?signature=private"
        with mock_http(
            response(HOME),
            response(EPISODE),
            response(status=302, headers={"Location": target}),
            requests.ConnectionError(target),
        ) as send:
            status, detail = PROBE("anime1.cc")
        self.assertEqual(send.call_args.args[0].url, target)
        self.assertEqual(status, STATUS.UNVERIFIED)
        self.assertEqual(
            detail, "驗證播放清單：ConnectionError · 單集 /123-1-2 · 主機 cdn_1.example"
        )

    def test_redirect_body_failure_reports_host_and_received_status(self):
        target = "https://edge.example/media.m3u8?signature=private"
        interrupted = response()
        interrupted._content = False
        interrupted._content_consumed = False
        interrupted.raw = InterruptedBody()
        with mock_http(
            response(HOME),
            response(EPISODE),
            response(status=302, headers={"Location": target}),
            interrupted,
        ):
            status, detail = PROBE("anime1.cc")
        self.assertEqual(status, STATUS.UNVERIFIED)
        self.assertEqual(
            detail,
            "驗證播放清單：HTTP 200（ChunkedEncodingError(ProtocolError)）"
            " · 單集 /123-1-2 · 主機 edge.example",
        )

    def test_request_hostname_rejects_invalid_characters(self):
        hostname = STATUS_SCRIPT["request_hostname"]
        self.assertIsNone(hostname("https://cdn%2f.example/media.m3u8"))

    def test_missing_episode_reports_listing_http_status(self):
        with mock_http(response("no links", status=200)):
            status, detail = PROBE("anime1.cc")
        self.assertEqual(status, STATUS.PARSE_FAILED)
        self.assertEqual(detail, "選集：找不到單集連結 · HTTP 200 · 單集 未選定 · 主機 anime1.cc")

    def test_transport_failure_matrix_through_wrapped_fetches(self):
        secret = "https://private.example/?token=secret"
        dns = requests.ConnectionError(secret)
        dns.__cause__ = socket.gaierror(secret)
        tls = requests.exceptions.SSLError(secret)
        tls.__cause__ = ssl.SSLError(secret)
        disconnected = requests.ConnectionError(secret)
        disconnected.__cause__ = RemoteDisconnected(secret)
        for failure, kind in (
            (dns, "gaierror"),
            (tls, "SSLError"),
            (disconnected, "RemoteDisconnected"),
            (requests.exceptions.ProxyError(secret), "ProxyError"),
            (requests.ConnectionError(secret), "ConnectionError"),
            (requests.ConnectTimeout(secret), "ConnectTimeout"),
            (requests.ReadTimeout(secret), "ReadTimeout"),
        ):
            for prefix in ((HOME,), (HOME, EPISODE)):
                with self.subTest(kind=kind, endpoint=len(prefix)):
                    # Use a fresh exception with the same cause for each request.
                    error = type(failure)(secret)
                    error.__cause__ = failure.__cause__
                    with mock_http(*(response(body) for body in prefix), error):
                        status, detail = PROBE("anime1.cc")
                    self.assertEqual(status, STATUS.UNVERIFIED)
                    self.assertIn(kind, detail)
                    self.assertNotRegex(detail, r"https?://|token|secret|private")

    def test_unexpected_http_status_and_challenge_matrix(self):
        player = '<h1 class="entry-title">測試</h1><iframe src="/_player_x_/203"></iframe>'
        endpoints = (
            ('<a href="/123/">整季</a>',),
            (HOME,),
            (HOME, player),
            (HOME, EPISODE),
            (HOME, EPISODE, MASTER),
        )
        cases = [(code, False) for code in (206, 304, 401, 403, 404, 408, 429, 500, 502, 599)]
        cases.extend(((200, True), (403, True)))
        for prefix in endpoints:
            for code, challenge in cases:
                with self.subTest(endpoint=prefix, code=code, challenge=challenge):
                    headers = {"cf-mitigated": "ChAlLeNgE"} if challenge else {}
                    # A 200 challenge can carry otherwise valid source content.
                    blocked = response(
                        EPISODE if len(prefix) == 1 else MEDIA, status=code, headers=headers
                    )
                    with mock_http(*(response(body) for body in prefix), blocked) as send:
                        status, detail = PROBE("anime1.cc")
                    self.assertEqual(status, STATUS.UNVERIFIED)
                    self.assertIn(f"HTTP {code}", detail)
                    self.assertEqual("Cloudflare" in detail, challenge)
                    self.assertEqual(send.call_count, len(prefix) + 1)

    def test_rejected_redirects_and_loops_are_unverified(self):
        for locations, description in (
            (("https://other.example/?token=private",), "跨站轉址"),
            (("https://[invalid/",), "無效轉址"),
            (("",), "HTTP 302"),
            (("/123-1-2",) * 3, "TooManyRedirects"),
        ):
            with self.subTest(locations=locations):
                with mock_http(
                    response(HOME),
                    *(response(status=302, headers={"Location": url}) for url in locations),
                ) as send:
                    status, detail = PROBE("anime1.cc")
                self.assertEqual(status, STATUS.UNVERIFIED)
                self.assertIn(description, detail)
                self.assertNotRegex(detail, r"https?://|token|private")
                self.assertEqual(send.call_count, 1 + len(locations))

    def test_complete_source_content_rejected_by_player_parser(self):
        title = '<h1 class="entry-title">測試</h1>'
        player = f'{title}<iframe src="/_player_x_/203"></iframe>'
        for bodies, reason in (
            (("empty",), "missing title"),
            ((title,), "missing a supported HLS player"),
            ((player, "<video></video>"), "missing a supported HLS player"),
            (
                (f'{title}<iframe src="/_player?url=ftp://cdn.example/a.m3u8"></iframe>',),
                "invalid HLS playlist URL",
            ),
        ):
            with self.subTest(reason=reason):
                with mock_http(response(HOME), *(response(body) for body in bodies)):
                    status, detail = PROBE("anime1.cc")
                self.assertEqual(status, STATUS.PARSE_FAILED)
                self.assertIn(reason, detail)

    def test_malformed_content_url_preserves_other_results(self):
        main = STATUS_SCRIPT["main"]
        bodies = {
            "https://anime1.cc/": HOME,
            "https://anime1.cc/123-1-2": EPISODE,
            "https://cdn.example/master.m3u8": MEDIA,
            "https://anime1.in/": '<a href="/show-10000001">最新一集</a>',
            "https://anime1.in/show-10000001": EPISODE.replace("/_player?", "https://[bad/?"),
        }

        def send(request, **kwargs):
            result = (
                response(bodies[request.url]) if request.url in bodies else response(status=503)
            )
            result.url = request.url
            result.request = request
            return result

        with TemporaryDirectory() as directory:
            output = Path(directory)
            health = output / "health.txt"
            with (
                patch.dict("os.environ", {"GITHUB_OUTPUT": str(health)}),
                patch("time.sleep"),
                patch("sys.stdout", new_callable=StringIO),
                patch("requests.adapters.HTTPAdapter.send", side_effect=send),
            ):
                main(output)
            results = json.loads(health.read_text().removeprefix("health="))
            self.assertTrue(all((output / f"{host}.svg").is_file() for host in results))
        self.assertEqual(
            {host: result["status"] for host, result in results.items()},
            {
                "anime1.one": STATUS.UNREACHABLE,
                "anime1.in": STATUS.PARSE_FAILED,
                "anime1.cc": STATUS.HEALTHY,
            },
        )
        self.assertNotIn("https://[bad/", results["anime1.in"]["detail"])

    def test_invalid_initial_and_variant_urls_are_content_errors(self):
        cases = (
            (EPISODE.replace("cdn.example", "cdn.example:abc"),),
            (EPISODE, MASTER.replace("variant.m3u8", "ftp://cdn.example/variant.m3u8")),
            (EPISODE, MASTER.replace("variant.m3u8", "https://cdn.example:99999/variant.m3u8")),
        )
        for bodies in cases:
            with self.subTest(bodies=bodies):
                with mock_http(response(HOME), *(response(body) for body in bodies)) as send:
                    status, detail = PROBE("anime1.cc")
                self.assertEqual(status, STATUS.PARSE_FAILED)
                self.assertIn("invalid HLS playlist URL", detail)
                self.assertEqual(send.call_count, 1 + len(bodies))

    def test_invalid_playlist_redirect_does_not_become_content_error(self):
        with mock_http(
            response(HOME),
            response(EPISODE),
            response(status=302, headers={"Location": "ftp://cdn.example/variant.m3u8"}),
        ):
            self.assertEqual(PROBE("anime1.cc")[0], STATUS.UNVERIFIED)

    def test_invalid_playlist_hostname_is_classified_by_url_origin(self):
        send = HTTPAdapter.send
        for host in ("cdn..example", "a" * 64 + ".example"):
            target = f"https://{host}/variant.m3u8?token=private"
            for redirected in (True, False):
                third = (
                    response(status=302, headers={"Location": target})
                    if redirected
                    else response(MASTER.replace("variant.m3u8", target))
                )
                pending = iter((response(HOME), response(EPISODE), third))

                def send_or_validate(adapter, request, *, pending=pending, **kwargs):
                    result = next(pending, None)
                    if result is None:
                        return send(adapter, request, **kwargs)
                    result.url = request.url
                    result.request = request
                    return result

                with (
                    self.subTest(host=host, redirected=redirected),
                    patch("requests.adapters.HTTPAdapter.send", send_or_validate),
                    patch("requests.sessions.get_environ_proxies", return_value={}),
                    patch("socket.getaddrinfo", side_effect=AssertionError("Unexpected DNS")),
                ):
                    status, detail = PROBE("anime1.cc")
                    self.assertEqual(
                        status, STATUS.UNVERIFIED if redirected else STATUS.PARSE_FAILED
                    )
                    self.assertNotRegex(detail, r"https?://|token|private")

    def test_playlist_accepts_header_variants(self):
        cases = {
            "trailing space and tab": MEDIA.replace("#EXTM3U", "#EXTM3U \t"),
            "header attributes": MEDIA.replace("#EXTM3U", '#EXTM3U x-tvg-url="guide.xml"'),
            "CRLF": MEDIA.replace("\n", "\r\n"),
            "BOM": "\ufeff" + MEDIA,
            "leading whitespace": " \t\r\n" + MEDIA,
        }
        for variation, body in cases.items():
            with (
                self.subTest(variation=variation),
                mock_http(response(HOME), response(EPISODE), response(body)),
            ):
                self.assertEqual(PROBE("anime1.cc")[0], STATUS.HEALTHY)

    def test_playlist_html_or_non_manifest_response_is_unverified(self):
        cases = (
            (200, "text/html; charset=utf-8", MEDIA),
            (202, "", "<html>Access denied</html>"),
            (200, "text/plain", "Access denied"),
            (204, "", ""),
        )
        for prefix in ((HOME, EPISODE), (HOME, EPISODE, MASTER)):
            for code, content_type, body in cases:
                with self.subTest(code=code, content_type=content_type, endpoint=len(prefix)):
                    with mock_http(
                        *(response(content) for content in prefix),
                        response(body, status=code, headers={"Content-Type": content_type}),
                    ):
                        status, detail = PROBE("anime1.cc")
                    self.assertEqual(status, STATUS.UNVERIFIED)
                    self.assertIn(f"HTTP {code}", detail)
                    self.assertNotIn("Access denied", detail)

    def test_same_host_http_player_is_supported(self):
        episode = '<h1 class="entry-title">測試</h1><iframe src="http://anime1.cc/_player_x_/203"></iframe>'
        player = '<video><source src="https://cdn.example/media.m3u8"></video>'
        with mock_http(
            response(HOME), response(episode), response(player), response(MEDIA)
        ) as send:
            self.assertEqual(PROBE("anime1.cc")[0], STATUS.HEALTHY)
        self.assertEqual(send.call_args_list[2].args[0].url, "http://anime1.cc/_player_x_/203")

    def test_monitor_errors_propagate_without_upstream_data(self):
        for prefix in ((), (HOME,)):
            with (
                self.subTest(prefix=prefix),
                mock_http(
                    *(response(body) for body in prefix), RuntimeError("https://private.example/")
                ),
            ):
                with self.assertRaisesRegex(RuntimeError, "^來源檢查程式錯誤（[^/]+）$"):
                    PROBE("anime1.cc")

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
                [response(status=302, headers={"Location": final_url}), response(status=404)],
                STATUS.UNVERIFIED,
                "驗證播放清單：HTTP 404（HTTPError） · 單集 /123-1-2 · 主機 edge.example",
            ),
            (
                [response(MEDIA.removesuffix("#EXT-X-ENDLIST\n"))],
                STATUS.PARSE_FAILED,
                "驗證播放清單：HLS playlist is not complete · HTTP 200（DownloadError）"
                " · 單集 /123-1-2 · 主機 variant.example",
            ),
            (
                [response(status=302, headers={"Location": final_url}), response(MEDIA)],
                STATUS.HEALTHY,
                "HLS 媒體播放清單已驗證（1 段） · 主機 edge.example",
            ),
        )
        for variant, expected, description in cases:
            with self.subTest(description=description):
                with mock_http(home, episode, master, *variant) as request:
                    status, detail = PROBE("anime1.cc")
                self.assertEqual(status, expected)
                self.assertEqual(detail, description)
                self.assertNotRegex(detail, r"https?://|\?|private|\.m3u8")
                self.assertEqual(
                    [call.args[0].url for call in request.call_args_list],
                    [
                        "https://anime1.cc/",
                        "https://anime1.cc/123-1-2?episode_token=private",
                        "https://cdn.example/master.m3u8",
                        variant_url,
                    ]
                    + ([final_url] if len(variant) == 2 else []),
                )
                for playlist in request.call_args_list[2:]:
                    self.assertEqual(playlist.kwargs["timeout"], (30, 30))
                    self.assertEqual(
                        playlist.args[0].headers["Referer"],
                        "https://anime1.cc/123-1-2?episode_token=private",
                    )

    def test_one_uses_production_episode_redirect_policy(self):
        responses = [
            response('<a href="/203-10000001">新集</a>'),
            response(status=301, headers={"Location": "/203-10000002"}),
        ]
        with mock_http(*responses) as request:
            status, detail = PROBE("anime1.one")
        self.assertEqual(status, STATUS.UNVERIFIED)
        self.assertEqual(
            detail,
            "解析播放器：unexpected redirect fetching Anime1 page · HTTP 301（FetchError）"
            " · 單集 /203-10000001 · 主機 anime1.one",
        )
        self.assertEqual(request.call_count, 2)

    def test_player_failure_is_safe_in_logs_and_health_output(self):
        main = STATUS_SCRIPT["main"]
        player_url = "https://anime1.in/_player_x_/203?signature=private"
        home = response('<a href="/show-10000001;token=private?token=private">新集</a>')
        episode = response(f'<h1 class="entry-title">新集</h1><iframe src="{player_url}"></iframe>')
        player = response(status=502)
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
                mock_http(*([home, episode, player] * 2)),
            ):
                main(output)
            log = stdout.getvalue()
            raw = github_output.read_text(encoding="utf-8").removeprefix("health=")
        self.assertEqual(log.count(detail), 2)
        self.assertEqual(
            json.loads(raw), {"anime1.in": {"status": STATUS.UNVERIFIED, "detail": detail}}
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
        with mock_http(*responses) as request:
            self.assertEqual(PROBE("anime1.one")[0], STATUS.HEALTHY)

        self.assertEqual(
            [call.args[0].url for call in request.call_args_list],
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
        incomplete = MEDIA.removesuffix("#EXT-X-ENDLIST\n")
        cases = (
            (requests.ReadTimeout(), response(MEDIA), STATUS.HEALTHY, "1 段"),
            (response(status=502), response(MEDIA), STATUS.HEALTHY, "1 段"),
            (requests.ReadTimeout(), requests.ReadTimeout(), STATUS.UNVERIFIED, "ReadTimeout"),
            (response(status=502), response(status=502), STATUS.UNVERIFIED, "HTTP 502"),
            (response(incomplete), response(incomplete), STATUS.PARSE_FAILED, "not complete"),
            (response(incomplete), response(MEDIA), STATUS.HEALTHY, "1 段"),
            (response(incomplete), response(status=404), STATUS.UNVERIFIED, "HTTP 404"),
            (response(status=404), response(incomplete), STATUS.UNVERIFIED, "HTTP 404"),
        )
        for first_variant, second_variant, expected, description in cases:
            with (
                self.subTest(description=description, expected=expected),
                patch("time.sleep") as sleep,
                patch("sys.stdout", new_callable=StringIO) as stdout,
                mock_http(
                    home,
                    episode,
                    response(MASTER),
                    first_variant,
                    home,
                    episode,
                    response(MASTER),
                    second_variant,
                ) as request,
            ):
                status, detail = retry("anime1.cc")
                self.assertEqual(status, expected)
                self.assertIn(description, detail)
                self.assertIn("30 秒後再檢查一次", stdout.getvalue())
                sleep.assert_called_once_with(30)
                self.assertEqual(
                    [call.args[0].url for call in request.call_args_list],
                    [
                        "https://anime1.cc/",
                        "https://anime1.cc/123-1-2",
                        "https://cdn.example/master.m3u8",
                        "https://cdn.example/variant.m3u8",
                    ]
                    * 2,
                )

    def test_two_round_status_matrix(self):
        retry = STATUS_SCRIPT["probe_with_retry"]
        rounds = {
            STATUS.UNREACHABLE: lambda: [response(status=503)],
            STATUS.PARSE_FAILED: lambda: [response("no links")],
            STATUS.UNVERIFIED: lambda: [response(HOME), response(status=404)],
            STATUS.HEALTHY: lambda: [response(HOME), response(EPISODE), response(MEDIA)],
        }
        for first, second in itertools.product(rounds, repeat=2):
            if first == STATUS.HEALTHY:
                continue
            expected = second if first == second or second == STATUS.HEALTHY else STATUS.UNVERIFIED
            with (
                self.subTest(first=first, second=second),
                patch("time.sleep") as sleep,
                patch("builtins.print"),
                mock_http(*rounds[first](), *rounds[second]()),
            ):
                self.assertEqual(retry("anime1.cc")[0], expected)
                sleep.assert_called_once_with(30)

    def test_first_success_skips_retry(self):
        retry = STATUS_SCRIPT["probe_with_retry"]
        with (
            mock_http(response(HOME), response(EPISODE), response(MEDIA)),
            patch("time.sleep") as sleep,
        ):
            self.assertEqual(retry("anime1.cc")[0], STATUS.HEALTHY)
        sleep.assert_not_called()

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
            "anime1.one": (STATUS.UNVERIFIED, "HTTP 404"),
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
            self.assertIn('fill="#335c9b"', (output / "anime1.one.svg").read_text(encoding="utf-8"))
            self.assertIn("anime1.in: 無法連線 (HTTP 503)", stdout.getvalue())
            self.assertCountEqual(
                [call.args[0] for call in probe.call_args_list],
                ["anime1.one", "anime1.one", "anime1.cc", "anime1.cc", "anime1.in", "anime1.in"],
            )
            self.assertEqual([call.args for call in sleep.call_args_list], [(30,)] * 3)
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
