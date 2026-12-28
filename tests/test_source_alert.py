import json
import runpy
import subprocess
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

SCRIPT = Path(__file__).resolve().parents[1] / ".github/scripts/source_alert.py"
ALERT = runpy.run_path(str(SCRIPT))
REPO = "HeiTang/AniCat-v2"
TITLE = ALERT["TITLE"]

HEALTHY = {"anime1.cc": {"status": "正常", "detail": "HLS 媒體播放清單已驗證"}}
FAILING = {
    "anime1.cc": {"status": "解析失敗", "detail": "驗證播放清單：HTTP 404"},
    "anime1.in": {"status": "無法連線", "detail": "HTTP 503"},
    "anime1.one": {"status": "正常", "detail": "HLS 媒體播放清單已驗證"},
}


class SourceAlertTests(unittest.TestCase):
    def test_find_issue_uses_open_bot_issue_and_excludes_pull_requests(self):
        gh = Mock(return_value="15\n31")
        with patch.dict(ALERT["find_issue"].__globals__, {"gh": gh}):
            self.assertEqual(ALERT["find_issue"](REPO), 15)
            gh.assert_called_once_with(
                "api",
                "--paginate",
                f"repos/{REPO}/issues?state=open&per_page=100&sort=created&direction=asc",
                "--jq",
                ".[] | select(.pull_request == null"
                f' and .title == {json.dumps(TITLE)} and .user.login == "github-actions[bot]")'
                " | .number",
            )

    def test_issue_lifecycle_including_failure_on_first_run(self):
        failed_body = (
            "來源功能檢查結果\n\n"
            "- `anime1.cc`：解析失敗（驗證播放清單：HTTP 404）\n"
            "- `anime1.in`：無法連線（HTTP 503）\n"
            "- `anime1.one`：正常（HLS 媒體播放清單已驗證）"
        )
        recovered_body = "所有受監測來源已恢復。\n\n- `anime1.cc`：正常（HLS 媒體播放清單已驗證）"
        run_link = "\n\n[查看執行紀錄](https://github.com/HeiTang/AniCat-v2/actions/runs/123)"
        cases = (
            (
                FAILING,
                "",
                call(
                    "issue",
                    "create",
                    "--repo",
                    REPO,
                    "--title",
                    TITLE,
                    "--body",
                    failed_body + run_link,
                ),
            ),
            (
                FAILING,
                "15",
                call("issue", "comment", "15", "--repo", REPO, "--body", failed_body + run_link),
            ),
            (
                HEALTHY,
                "15",
                call(
                    "issue", "close", "15", "--repo", REPO, "--comment", recovered_body + run_link
                ),
            ),
            (HEALTHY, "", None),
        )
        for results, issue, expected in cases:
            with (
                self.subTest(results=results, issue=issue),
                patch.dict(
                    "os.environ",
                    {
                        "ANICAT_SOURCE_HEALTH": json.dumps(results),
                        "GITHUB_REPOSITORY": REPO,
                        "GITHUB_RUN_ID": "123",
                    },
                    clear=True,
                ),
                patch("builtins.print"),
            ):
                gh = Mock(side_effect=[issue, "https://example.test/issue/15"])
                with patch.dict(ALERT["main"].__globals__, {"gh": gh}):
                    ALERT["main"]()
                self.assertEqual(gh.call_args_list[0].args[:2], ("api", "--paginate"))
                self.assertEqual(gh.call_args_list[1:], [expected] if expected else [])

    def test_empty_health_fails_the_job_without_reconciling_an_issue(self):
        with (
            patch.dict("os.environ", {"ANICAT_SOURCE_HEALTH": ""}, clear=True),
            patch("subprocess.run") as gh,
            self.assertRaisesRegex(SystemExit, "沒有產出健康狀態"),
        ):
            runpy.run_path(str(SCRIPT), run_name="__main__")
        gh.assert_not_called()

    def test_gh_failure_fails_the_job_without_an_issue_write(self):
        with (
            patch.dict(
                "os.environ",
                {"ANICAT_SOURCE_HEALTH": json.dumps(FAILING), "GITHUB_REPOSITORY": REPO},
                clear=True,
            ),
            patch(
                "subprocess.run",
                side_effect=subprocess.CalledProcessError(1, "gh", stderr="HTTP 403"),
            ) as gh,
            self.assertRaisesRegex(SystemExit, "HTTP 403"),
        ):
            runpy.run_path(str(SCRIPT), run_name="__main__")
        gh.assert_called_once()
        self.assertEqual(gh.call_args.args[0][:3], ["gh", "api", "--paginate"])

    def test_gh_create_failure_returns_a_failed_exit(self):
        no_open_issue = subprocess.CompletedProcess("gh", 0, stdout="")
        failure = subprocess.CalledProcessError(1, "gh", stderr="HTTP 403")
        with (
            patch.dict(
                "os.environ",
                {"ANICAT_SOURCE_HEALTH": json.dumps(FAILING), "GITHUB_REPOSITORY": REPO},
                clear=True,
            ),
            patch("subprocess.run", side_effect=[no_open_issue, failure]) as gh,
            patch("builtins.print"),
            self.assertRaisesRegex(SystemExit, "HTTP 403"),
        ):
            runpy.run_path(str(SCRIPT), run_name="__main__")
        self.assertEqual(gh.call_count, 2)
        self.assertEqual(gh.call_args.args[0][:3], ["gh", "issue", "create"])
