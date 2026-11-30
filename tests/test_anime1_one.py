import subprocess
import unittest
from contextlib import redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import Mock, patch

import requests

from anicat.cli import EXIT_FAILURE, EXIT_OK, main
from anicat.client import Anime1Client
from anicat.constants import DEFAULT_MAX_FILENAME_STEM_LENGTH
from anicat.errors import AniCatError, DownloadError, FetchError, ParseError
from anicat.gui import GuiEvent, run_download
from anicat.hls import parse_hls_episode
from anicat.hls_downloader import HlsManifest, download_hls_episode
from anicat.hls_segments import SegmentSpec
from anicat.models import DownloadResult, Episode
from anicat.options import DownloadOptions
from anicat.service import AniCatService
from anicat.urls import ensure_supported_url, is_episode_url, is_season_url

BASE = "https://anime1.one"
SEASON = f"{BASE}/123/"
EPISODE = f"{BASE}/123-10002000"
PLAYER = f"{BASE}/_player_y_/456"
ALTERNATE_PLAYER = f"{BASE}/_player_x_/789"
PLAYLIST = "https://cdn.example/video/index.m3u8"
ALTERNATE_PLAYLIST = "https://cdn.example/alternate/index.m3u8"
TITLE = '<h1 class="entry-title">動畫 [02]</h1>'
EPISODE_HTML = TITLE + '<iframe src="/_player_y_/456"></iframe>'
DEFAULT_BUTTON = '<button class="play-select" url="/_player_y_/456">1</button>'
ALTERNATE_BUTTON = '<button class="play-select" url="/_player_x_/789">2</button>'
PLAYER_HTML = f'<video class="video-js"><source src="{PLAYLIST}"></video>'


class Anime1OneTests(unittest.TestCase):
    def test_url_shapes(self):
        self.assertTrue(is_episode_url(f"{EPISODE}/?share=1#disqus_thread"))
        self.assertFalse(is_season_url(EPISODE))
        self.assertTrue(is_season_url(SEASON))
        self.assertTrue(is_season_url(f"{SEASON}page/2"))
        self.assertFalse(is_episode_url(SEASON))

        for url in (
            f"{BASE}/",
            f"{BASE}/123-01-0002",
            f"{BASE}/foo-10002000",
            f"{BASE}/123-10002000;extra",
            f"{BASE}/_player_y_/456",
            "https://anime1.one.example/123/",
            "https://user@anime1.one/123/",
            "https://anime1.one:8443/123/",
        ):
            with self.subTest(url=url), self.assertRaises(AniCatError):
                ensure_supported_url(url)

    def test_season_uses_canonical_urls_and_deduplicates_across_inputs_and_pages(self):
        client = Mock()
        client.get_page.side_effect = {
            SEASON: """
                <h2 class="entry-title"><a rel="bookmark" href="/123-10002000">2</a></h2>
                <h2 class="entry-title"><a rel="bookmark" href="/987-10003000">other show</a></h2>
                <a rel="bookmark" href="/123-10003000">outside the entry title</a>
                <div class="nav-previous"><a href="/123/page/2">上一頁</a></div>
            """,
            f"{SEASON}page/2": """
                <h2 class="entry-title"><a rel="bookmark" href="/123-10002000/?share=1#x">2</a></h2>
                <h2 class="entry-title"><a rel="bookmark" href="/123-10002000#other">2</a></h2>
                <h2 class="entry-title"><a rel="bookmark" href="/123-10001000">1</a></h2>
            """,
        }.__getitem__
        service = AniCatService(DownloadOptions(Path()), client_factory=lambda: client)

        self.assertEqual(
            service.collect_episode_urls(
                ["http://www.anime1.one/123#other", f"{EPISODE}/?share=1#x"]
            ),
            [EPISODE, f"{BASE}/123-10001000"],
        )
        self.assertEqual(
            [call.args[0] for call in client.get_page.call_args_list],
            [SEASON, f"{SEASON}page/2"],
        )

    def test_explicit_alternate_inputs_are_canonicalized_and_deduplicated(self):
        service = AniCatService(DownloadOptions(Path()), client_factory=Mock)
        self.assertEqual(
            service.collect_episode_urls(
                [f"{EPISODE}/?share=1#other", f"{EPISODE}#other", f"{EPISODE}#disqus_thread"]
            ),
            [f"{EPISODE}#other", EPISODE],
        )

    def test_pagination_rejects_different_series(self):
        client = Mock()
        client.get_page.return_value = (
            f'<h2 class="entry-title"><a rel="bookmark" href="{EPISODE}">2</a></h2>'
            '<div class="nav-previous"><a href="/987/page/2">上一頁</a></div>'
        )
        service = AniCatService(DownloadOptions(Path()), client_factory=lambda: client)
        with self.assertRaisesRegex(ParseError, "outside the requested series"):
            service.collect_episode_urls([SEASON])
        client.get_page.assert_called_once_with(SEASON)

    def test_absent_or_external_player_fails_without_fetch(self):
        fetch = Mock()
        for html in (TITLE, TITLE + '<iframe src="https://example.com/_player_y_/456"></iframe>'):
            with self.subTest(html=html), self.assertRaisesRegex(ParseError, "missing.*HLS player"):
                parse_hls_episode(html, EPISODE, fetch)
        fetch.assert_not_called()

    def test_invalid_player_playlist_is_rejected(self):
        fetch = Mock(return_value='<video><source src="file:///tmp/episode.m3u8"></video>')
        with self.assertRaisesRegex(ParseError, "invalid HLS playlist URL"):
            parse_hls_episode(EPISODE_HTML, EPISODE, fetch)
        fetch.assert_called_once_with(PLAYER)

    def test_alternate_uses_default_if_second_button_is_absent(self):
        for buttons in ("", DEFAULT_BUTTON):
            with self.subTest(buttons=buttons):
                fetch = Mock(return_value=PLAYER_HTML)
                playlist, _title, suffix = parse_hls_episode(
                    EPISODE_HTML + buttons, f"{EPISODE}#other", fetch
                )
                self.assertEqual(playlist, PLAYLIST)
                self.assertEqual(suffix, " [other fallback]")
                fetch.assert_called_once_with(PLAYER)

    def test_invalid_second_button_is_not_fetched_or_replaced_by_another_player(self):
        for attributes in (
            "",
            'url="https://example.com/_player_x_/789"',
            'url="http://anime1.one/_player_x_/789"',
            'url="/_player_x_/not-numeric"',
        ):
            fetch = Mock()
            html = (
                EPISODE_HTML
                + DEFAULT_BUTTON
                + f'<button class="play-select" {attributes}>2</button>'
                + ALTERNATE_BUTTON
            )
            with (
                self.subTest(attributes=attributes),
                self.assertRaisesRegex(ParseError, "missing.*HLS player"),
            ):
                parse_hls_episode(html, f"{EPISODE}#other", fetch)
            fetch.assert_not_called()

    @patch("anicat.service.download_hls_episode")
    @patch("anicat.gui.find_ffmpeg", return_value="ffmpeg")
    @patch.object(Anime1Client, "get_page")
    def test_gui_queues_canonical_url_and_uses_hls(self, get_page, _ffmpeg, download):
        get_page.side_effect = {
            EPISODE: EPISODE_HTML + DEFAULT_BUTTON + ALTERNATE_BUTTON,
            PLAYER: PLAYER_HTML,
            ALTERNATE_PLAYER: f'<video><source src="{ALTERNATE_PLAYLIST}"></video>',
        }.__getitem__
        download.side_effect = lambda episode, output, **kwargs: DownloadResult(
            episode, output / "video.mp4", "downloaded", 42, 42
        )
        for fragment, canonical, player, playlist in (
            ("#x", EPISODE, PLAYER, PLAYLIST),
            ("#other", f"{EPISODE}#other", ALTERNATE_PLAYER, ALTERNATE_PLAYLIST),
        ):
            with self.subTest(fragment=fragment):
                get_page.reset_mock()
                download.reset_mock()
                events: Queue[GuiEvent | None] = Queue()

                run_download([f"{EPISODE}/?share=1{fragment}"], Path(), events)

                item_events = []
                while (event := events.get_nowait()) is not None:
                    if event.kind == "item":
                        item_events.append((event.url, event.state))
                self.assertEqual(
                    item_events,
                    [(canonical, "queued"), (canonical, "resolving"), (canonical, "done")],
                )
                self.assertEqual(
                    [call.args[0] for call in get_page.call_args_list], [EPISODE, player]
                )
                download.assert_called_once()
                episode = download.call_args.args[0]
                self.assertEqual((episode.page_url, episode.stream_url), (canonical, playlist))
                self.assertEqual(episode.stream_type, "hls")

    def test_site_html_redirect_is_not_followed(self):
        session = Mock(spec=requests.Session)
        redirect = requests.Response()
        redirect.status_code = 302
        redirect.headers["Location"] = "https://example.com/redirected-player"
        redirect.raw = BytesIO()
        session.request.return_value = redirect

        with self.assertRaisesRegex(FetchError, "unexpected redirect"):
            Anime1Client(session=session).get_page(PLAYER)
        session.request.assert_called_once()
        self.assertFalse(session.request.call_args.kwargs["allow_redirects"])

    @patch("anicat.hls_downloader.find_ffmpeg", return_value="ffmpeg")
    @patch("anicat.hls_downloader.requests.get")
    @patch.object(Anime1Client, "get_page")
    def test_cli_reports_unavailable_and_invalid_playlist(self, get_page, get_playlist, _ffmpeg):
        get_page.side_effect = {
            EPISODE: EPISODE_HTML + DEFAULT_BUTTON + ALTERNATE_BUTTON,
            PLAYER: PLAYER_HTML,
            ALTERNATE_PLAYER: f'<video><source src="{ALTERNATE_PLAYLIST}"></video>',
        }.__getitem__
        for status, fragment, used_playlist, expected in (
            (404, "#other", ALTERNATE_PLAYLIST, "could not fetch HLS playlist"),
            (200, "#x", PLAYLIST, "not complete"),
        ):
            response = requests.Response()
            response.status_code = status
            response.raw = BytesIO(b"<html>unavailable</html>")
            get_playlist.return_value = response
            with (
                self.subTest(status=status),
                self.assertLogs("anicat.service", level="WARNING") as logs,
                redirect_stdout(StringIO()),
                TemporaryDirectory() as output,
            ):
                code = main(
                    [
                        "--no-progress",
                        "--retries",
                        "0",
                        "-o",
                        output,
                        f"{EPISODE}/?share=1{fragment}",
                    ]
                )
                self.assertEqual(code, EXIT_FAILURE)
                self.assertIn(expected, logs.output[0])
                self.assertEqual(list(Path(output).iterdir()), [])
                self.assertEqual(get_playlist.call_args.args, (used_playlist,))
                self.assertEqual(get_playlist.call_args.kwargs["headers"], {"Referer": EPISODE})


class Anime1OneOutputTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.output = Path(directory)
        self.default_path = self.output / "動畫 [02].mp4"
        self.alternate_path = self.output / "動畫 [02] [other].mp4"
        self.fallback_path = self.output / "動畫 [02] [other fallback].mp4"
        self.pages = {
            EPISODE: EPISODE_HTML + DEFAULT_BUTTON + ALTERNATE_BUTTON,
            PLAYER: PLAYER_HTML,
            ALTERNATE_PLAYER: f'<video><source src="{ALTERNATE_PLAYLIST}"></video>',
        }
        self.enterContext(
            patch.object(Anime1Client, "get_page", side_effect=self.pages.__getitem__)
        )
        self.enterContext(patch("anicat.gui.find_ffmpeg", return_value="ffmpeg"))
        self.enterContext(patch("anicat.hls_downloader.find_ffmpeg", return_value="ffmpeg"))
        self.preflight = self.enterContext(
            patch("anicat.hls_downloader._validate_hls_sources", return_value=None)
        )
        self.enterContext(patch("anicat.hls_downloader._validate_output"))
        self.enterContext(patch("anicat.hls_downloader._run_ffmpeg", self.remux))

    def remux(self, command):
        self.assertEqual(command[command.index("-referer") + 1], EPISODE)
        playlist = command[command.index("-i") + 1]
        payload = {PLAYLIST: b"default bytes", ALTERNATE_PLAYLIST: b"alternate bytes"}[playlist]
        Path(command[-1]).write_bytes(payload)
        return subprocess.CompletedProcess(command, 0), "", ()

    def run_cli(self, *args):
        with redirect_stdout(StringIO()):
            return main(
                [
                    "--no-progress",
                    "--concurrency",
                    "1",
                    "--retries",
                    "1",
                    "-o",
                    str(self.output),
                    *args,
                ]
            )

    def test_cli_sequential_download_skip_and_alternate_retry_with_fallback(self):
        self.assertEqual(self.run_cli(EPISODE), EXIT_OK)
        self.assertEqual(self.run_cli(f"{EPISODE}#other"), EXIT_OK)
        self.assertEqual(self.default_path.read_bytes(), b"default bytes")
        self.assertEqual(self.alternate_path.read_bytes(), b"alternate bytes")

        self.preflight.reset_mock()
        self.assertEqual(self.run_cli(EPISODE, f"{EPISODE}#other"), EXIT_OK)
        self.preflight.assert_not_called()

        self.pages[EPISODE] = EPISODE_HTML
        self.default_path.write_bytes(b"keep this default")
        attempts = []

        def retry(command):
            self.assertEqual(self.alternate_path.read_bytes(), b"alternate bytes")
            self.assertFalse(self.fallback_path.exists())
            attempts.append(command)
            if len(attempts) == 1:
                return subprocess.CompletedProcess(command, 1), "", ()
            return self.remux(command)

        with patch("anicat.hls_downloader._run_ffmpeg", side_effect=retry):
            self.assertEqual(self.run_cli("--overwrite", f"{EPISODE}#other"), EXIT_OK)
        self.assertEqual(len(attempts), 2)
        self.assertEqual(self.default_path.read_bytes(), b"keep this default")
        self.assertEqual(self.alternate_path.read_bytes(), b"alternate bytes")
        self.assertEqual(self.fallback_path.read_bytes(), b"default bytes")

    def test_cli_downloads_alternate_when_it_returns_after_fallback(self):
        full_page = self.pages[EPISODE]
        self.pages[EPISODE] = EPISODE_HTML
        self.assertEqual(self.run_cli(f"{EPISODE}#other"), EXIT_OK)
        self.assertEqual(self.fallback_path.read_bytes(), b"default bytes")
        self.assertFalse(self.alternate_path.exists())

        self.pages[EPISODE] = full_page
        self.assertEqual(self.run_cli(f"{EPISODE}#other"), EXIT_OK)
        self.assertEqual(self.alternate_path.read_bytes(), b"alternate bytes")
        self.assertEqual(self.fallback_path.read_bytes(), b"default bytes")

    def test_gui_concurrent_downloads_preserve_both_streams(self):
        barrier = Barrier(2, timeout=5)

        def remux_together(command):
            barrier.wait()
            return self.remux(command)

        events: Queue[GuiEvent | None] = Queue()
        with patch("anicat.hls_downloader._run_ffmpeg", side_effect=remux_together):
            run_download([EPISODE, f"{EPISODE}/?share=1#other"], self.output, events)

        completed = {}
        while (event := events.get_nowait()) is not None:
            if event.kind == "item" and event.state == "done":
                completed[event.url] = event.detail
        self.assertEqual(
            completed,
            {EPISODE: str(self.default_path), f"{EPISODE}#other": str(self.alternate_path)},
        )
        self.assertEqual(self.default_path.read_bytes(), b"default bytes")
        self.assertEqual(self.alternate_path.read_bytes(), b"alternate bytes")

    def test_alternate_filename_stays_distinct_at_truncation_boundary(self):
        prefix = "a" * (DEFAULT_MAX_FILENAME_STEM_LENGTH - len(" [other]"))
        self.pages[EPISODE] = self.pages[EPISODE].replace("動畫 [02]", prefix + " [OTHER] more")
        self.assertEqual(self.run_cli(EPISODE, f"{EPISODE}#other"), EXIT_OK)
        self.assertEqual((self.output / f"{prefix} [OTHER].mp4").read_bytes(), b"default bytes")
        self.assertEqual(
            (self.output / f"{prefix[:-1]} [other].mp4").read_bytes(), b"alternate bytes"
        )

    def test_segment_requests_use_episode_referer_without_fragment(self):
        segments = (SegmentSpec("https://cdn.example/first.ts", 1),)
        self.preflight.return_value = HlsManifest(PLAYLIST, len(segments), 1, segments)
        episode = Episode(f"{EPISODE}#other", "動畫 [02]", PLAYLIST, stream_type="hls")
        with (
            patch(
                "anicat.hls_downloader.download_segments", side_effect=DownloadError("segment")
            ) as fetch_segments,
            self.assertRaisesRegex(DownloadError, "segment"),
        ):
            download_hls_episode(episode, self.output)
        fetch_segments.assert_called_once()
        self.assertEqual(fetch_segments.call_args.kwargs["headers"], {"Referer": EPISODE})
