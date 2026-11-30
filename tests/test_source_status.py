"""Protect the README badge from reporting a blocked homepage as reachable."""

import io
import runpy
import unittest
from email.message import Message
from http.client import RemoteDisconnected
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError

SCRIPT = Path(__file__).resolve().parents[1] / ".github/scripts/source_status.py"
HOST = "anime1.cc"
URL = f"https://{HOST}/"


class SourceStatusTests(unittest.TestCase):
    def test_probe_reports_reachability(self):
        available = MagicMock(status=200, url=URL, headers={})
        challenge = MagicMock(status=200, url=URL, headers={"cf-mitigated": "challenge"})
        redirect = MagicMock(status=200, url="https://example.com/", headers={})
        cases = (
            (available, True, "HTTP 200"),
            (challenge, False, "Cloudflare 驗證"),
            (redirect, False, "跨站轉址"),
            (
                HTTPError(URL, 403, "Forbidden", Message(), io.BytesIO()),
                False,
                "HTTP 403",
            ),
            (
                HTTPError(URL, 522, "Timeout", Message(), io.BytesIO()),
                False,
                "HTTP 522",
            ),
            (URLError("DNS lookup failed"), False, "連線失敗"),
            (RemoteDisconnected("closed before headers"), False, "連線失敗"),
        )
        for response, reachable, detail in cases:
            with self.subTest(detail=detail), patch("urllib.request.urlopen") as urlopen:
                if isinstance(response, Exception):
                    urlopen.side_effect = response
                else:
                    urlopen.return_value.__enter__.return_value = response
                script = runpy.run_path(str(SCRIPT))
                self.assertEqual(script["probe"](HOST), (reachable, detail))
