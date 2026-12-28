"""Reconcile one GitHub issue with the active HLS source checks."""

import json
import os
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

TITLE = "AniCat 來源功能異常"
Action = Literal["open", "update", "close", "none"]


def issue_action(
    previous: Mapping[str, bool], current: Mapping[str, bool], open_issue: int | None
) -> Action:
    if not current:
        return "none"
    if all(current.values()):
        return "close" if open_issue is not None else "none"
    if open_issue is not None:
        return "update"
    if any(previous.get(host) is True and not healthy for host, healthy in current.items()):
        return "open"
    return "none"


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
        f".[] | select(.pull_request == null and .title == {json.dumps(TITLE)}) | .number",
    )
    return int(matches.splitlines()[0]) if matches else None


def snapshot(raw: str) -> dict[str, bool]:
    health = json.loads(raw)
    if (
        not isinstance(health, dict)
        or not health
        or not all(isinstance(value, bool) for value in health.values())
    ):
        raise ValueError("Expected a nonempty JSON object mapping sources to booleans")
    return health


def main(state_file: Path) -> None:
    raw = os.environ["ANICAT_SOURCE_HEALTH"]
    current = snapshot(raw)
    previous = snapshot(state_file.read_text(encoding="utf-8")) if state_file.exists() else {}
    dry_run = os.environ.get("ANICAT_SOURCE_ALERT_DRY_RUN") == "1"
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if dry_run:
        simulated_issue = os.environ.get("ANICAT_SOURCE_ALERT_OPEN_ISSUE")
        open_issue = int(simulated_issue) if simulated_issue else None
    else:
        open_issue = find_issue(repo)
    action = issue_action(previous, current, open_issue)
    print(f"來源通知：{action}" + ("（dry-run）" if dry_run else ""))
    if dry_run:
        return

    lines = ["所有受監測來源已恢復。" if action == "close" else "來源功能檢查結果", ""]
    for host, healthy in current.items():
        lines.append(f"- `{host}`：{'正常' if healthy else '異常'}")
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

    # Advance the baseline only after a successful reconciliation.
    state_file.write_text(raw, encoding="utf-8")


if __name__ == "__main__":
    try:
        main(Path(sys.argv[1]))
    except subprocess.CalledProcessError as error:
        sys.exit(error.stderr.strip() or f"gh failed with exit code {error.returncode}")
