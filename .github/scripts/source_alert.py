"""Reconcile one GitHub issue with the active HLS source checks."""

import json
import os
import subprocess
import sys
from collections.abc import Mapping
from typing import Literal

TITLE = "AniCat 來源功能異常"
BOT = "github-actions[bot]"
ALERT_STATES = {"解析失敗", "無法連線"}
STATES = ALERT_STATES | {"正常", "無法驗證"}
Action = Literal["open", "update", "close", "none"]


def issue_action(current: Mapping[str, tuple[str, str]], open_issue: int | None) -> Action:
    if not any(status in ALERT_STATES for status, _ in current.values()):
        return "close" if open_issue is not None else "none"
    return "update" if open_issue is not None else "open"


def gh(*args: str) -> str:
    return subprocess.run(
        ["gh", *args], check=True, capture_output=True, text=True, timeout=30
    ).stdout.strip()


def find_issue(repo: str) -> int | None:
    matches = gh(
        "api",
        "--paginate",
        f"repos/{repo}/issues?state=open&per_page=100&sort=created&direction=asc",
        "--jq",
        ".[] | select(.pull_request == null"
        f" and .title == {json.dumps(TITLE)} and .user.login == {json.dumps(BOT)}) | .number",
    )
    return int(matches.splitlines()[0]) if matches else None


def read_health(raw: str) -> dict[str, tuple[str, str]]:
    if not raw:
        raise ValueError("來源檢查沒有產出健康狀態，請查看 Pages build 的檢查步驟")
    health = json.loads(raw)
    if not isinstance(health, dict) or not health:
        raise ValueError("來源健康狀態必須是非空 JSON 物件")
    results: dict[str, tuple[str, str]] = {}
    for host, result in health.items():
        if not isinstance(result, dict):
            raise ValueError(f"來源健康狀態格式錯誤：{host}")
        status, detail = result.get("status"), result.get("detail")
        if not isinstance(status, str) or status not in STATES or not isinstance(detail, str):
            raise ValueError(f"來源健康狀態格式錯誤：{host}")
        results[host] = (status, detail)
    return results


def main() -> None:
    current = read_health(os.environ.get("ANICAT_SOURCE_HEALTH", ""))
    repo = os.environ["GITHUB_REPOSITORY"]
    open_issue = find_issue(repo)
    action = issue_action(current, open_issue)
    print(f"來源通知：{action}")

    heading = "來源功能檢查結果"
    if action == "close":
        heading = (
            "所有受監測來源已恢復。"
            if all(status == "正常" for status, _ in current.values())
            else "本次來源檢查未觸發告警，以下列出各站最新狀態。"
        )
    lines = [heading, ""]
    for host, (status, detail) in current.items():
        lines.append(f"- `{host}`：{status}（{detail}）")
    if run_id := os.environ.get("GITHUB_RUN_ID"):
        server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
        lines.extend(("", f"[查看執行紀錄]({server}/{repo}/actions/runs/{run_id})"))
    body = "\n".join(lines)

    if action == "open":
        print(gh("issue", "create", "--repo", repo, "--title", TITLE, "--body", body))
    elif action == "update":
        print(gh("issue", "comment", str(open_issue), "--repo", repo, "--body", body))
    elif action == "close":
        gh("issue", "close", str(open_issue), "--repo", repo, "--comment", body)


if __name__ == "__main__":
    try:
        main()
    except ValueError as error:
        sys.exit(str(error))
    except subprocess.CalledProcessError as error:
        sys.exit(error.stderr.strip() or f"gh failed with exit code {error.returncode}")
