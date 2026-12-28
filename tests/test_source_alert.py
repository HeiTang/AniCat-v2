import runpy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / ".github/scripts/source_alert.py"
ALERT = runpy.run_path(str(SCRIPT))
ISSUE_ACTION = ALERT["issue_action"]
HOST = "anime1.cc"
SECOND_HOST = "anime1.in"


class SourceAlertTests(unittest.TestCase):
    def test_incident_lifecycle(self):
        healthy = {HOST: True, SECOND_HOST: True}
        failing = {HOST: False, SECOND_HOST: True}
        cases = (
            ({}, healthy, None, "none"),
            ({}, failing, None, "none"),
            (healthy, failing, None, "open"),
            (failing, failing, None, "none"),
            (failing, {HOST: False, SECOND_HOST: False}, None, "open"),
            (healthy, failing, 15, "update"),
            (failing, failing, 15, "update"),
            (failing, healthy, 15, "close"),
            (failing, healthy, None, "none"),
            (failing, {}, 15, "none"),
        )
        for previous, current, issue, expected in cases:
            with self.subTest(previous=previous, current=current, issue=issue):
                self.assertEqual(ISSUE_ACTION(previous, current, issue), expected)

    def test_dry_run_skips_github_and_keeps_previous_state(self):
        with TemporaryDirectory() as directory:
            state = Path(directory) / "health.json"
            old_health = '{"anime1.cc":true}'
            state.write_text(old_health, encoding="utf-8")
            with (
                patch.dict(
                    "os.environ",
                    {
                        "ANICAT_SOURCE_HEALTH": '{"anime1.cc":false}',
                        "ANICAT_SOURCE_ALERT_DRY_RUN": "1",
                    },
                    clear=True,
                ),
                patch("subprocess.run") as gh,
                patch("builtins.print") as output,
            ):
                ALERT["main"](state)

            gh.assert_not_called()
            output.assert_called_once_with("來源通知：open（dry-run）")
            self.assertEqual(state.read_text(encoding="utf-8"), old_health)
