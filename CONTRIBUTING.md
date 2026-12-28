# Contributing

AniCat-v2 是一個 CLI 下載工具，不是一次性的腳本集合。任何改動都應該維持清楚的模組邊界、可測試性與可重現的 release 流程。

## 專案結構

```txt
.
├── src/anicat/
│   ├── cli.py                  # CLI 參數、輸出、exit code
│   ├── service.py              # URL 展開、併發下載協調、錯誤隔離
│   ├── client.py               # HTTP session、timeout、retry、page/API/video request
│   ├── extractor.py            # provider routing、HTML/API parser
│   ├── downloader.py           # Range 續傳、Content-Range 驗證、原子寫入
│   ├── progress.py             # Rich 進度列
│   ├── options.py              # options 與 validation
│   ├── models.py               # domain models / progress events
│   ├── urls.py                 # URL classification / source detection / dedupe
│   ├── constants.py            # package metadata / default values
│   ├── errors.py               # domain-specific exceptions
│   ├── logging_config.py       # logging level 與 handler 設定
│   └── py.typed                # PEP 561 typed package marker
├── tests/                      # 離線單元測試
├── .github/workflows/ci.yml    # CI quality gate
├── .pre-commit-config.yaml     # Pre-commit Hooks
├── pyproject.toml
├── uv.lock
├── CHANGELOG.md
├── README.md
└── CONTRIBUTING.md
```

## 開發環境

- 需求：

  - Python `>=3.12,<4.0`
  - uv

- 安裝：

   ```bash
   git clone https://github.com/HeiTang/AniCat-v2.git
   cd AniCat-v2
   uv sync --locked
   uv run pre-commit install
   ```

- 啟動：執行 `uv run anicat --help` 檢查命令列入口。使用含 Tk 的 Python 時，也可用 `uv run anicat-gui` 啟動桌面介面。

- 預覽官網：在專案根目錄執行 `python3 -m http.server 8765 --bind 127.0.0.1 --directory website`，開啟 `http://127.0.0.1:8765`。

- 常用檢查：

   ```bash
   uv run ruff format --check .
   uv run ruff check .
   uv run pyright
   uv run python -m unittest
   uv run python -m compileall src/anicat tests
   uv lock --check
   ```

- 完整 pre-commit：

   ```bash
   uv run pre-commit run --all-files
   ```

## 設計原則

- **CLI 保持薄**：`cli.py` 只處理參數、輸出與 exit code，不放下載邏輯。
- **Service 負責協調**：`service.py` 負責 URL 展開、併發、client lifecycle 與錯誤隔離。
- **Extractor 只解析**：`extractor.py` 負責把頁面/API response 轉成 `Episode`，不做檔案寫入。
- **Downloader 不知道 Anime1**：`downloader.py` 只處理 stream、Range、`.part`、驗證與檔案輸出。
- **Client 只做 HTTP**：`client.py` 不放 parser 邏輯，也不決定下載檔名。
- **依賴反轉**：跨模組互動優先用 `Protocol` 或清楚的 domain model，不讓測試依賴真實網路。
- **小 Patch 優先**：不要把 bug fix、重構、文件改寫、release 準備混在同一個 commit。

## 新增或修改 Provider

> 不要把新網域當成舊網域 alias 硬塞。先判斷來源的下載模型：

| 模型 | 處理方式 |
|---|---|
| direct MP4 | 可沿用目前 downloader |
| API 回傳 MP4 | 新增 provider-specific extractor |
| HLS / m3u8 | 需要新的 HLS backend，不要塞進 MP4 downloader |

現有 HLS 的分段與格式限制見 [hls_segments.py](src/anicat/hls_segments.py)，輸出驗證見 [hls_downloader.py](src/anicat/hls_downloader.py)。

新增 Provider 時至少要補：

- URL classification tests
- parser unit tests
- service / downloader 邊界測試
- README 支援來源表格
- CHANGELOG

真實來源的功能檢查由 GitHub Pages 排程處理，開發時也可手動執行。預設 CI 的單元測試使用離線資料。

## 測試策略

- 預設測試不能依賴外部網站。

   ```bash
   uv run python -m unittest
   ```

- 手動檢查真實來源，並把狀態標籤寫入暫存目錄：

   ```bash
   uv run --locked python .github/scripts/source_status.py "$(mktemp -d)"
   ```

- 測試要求：

   - parser 測試用手寫 HTML fixture 覆蓋 selector 與 edge cases。
   - downloader 測試必須覆蓋 resume、Range、`Content-Range`、server 忽略 Range、incomplete stream。
   - CLI 測試要覆蓋 exit code 與非 TTY 行為。
   - 新增 options 時要補 validation tests。
   - 若要加入真實 HTML fixture，只保留 parser 必要 DOM 片段，不提交整頁 response、cookie、短期 token 或下載影片。

## 手動執行 CI/CD

在 GitHub Actions 可手動執行 `CI` 檢查分支，也可在 `main` 手動執行 `GitHub Pages` 更新官網與來源標籤。 手動部署前先確認該版本的 CI 已通過。

```bash
gh workflow run ci.yml --ref main
gh workflow run pages.yml --ref main
```

## 來源狀態排程

`GitHub Pages` workflow 每天台灣時間 06:15 排程。官網與 README 的標籤顯示實際檢查時間。檢查由官網來源表格的 `data-source-check` 設定，從各 HLS 來源首頁或作品清單挑一集，用 AniCat 解析後檢查播放清單。能讀取 m3u8 顯示正常，首頁可用但選集、播放器或播放清單失敗顯示解析失敗，首頁無法使用則顯示無法連線。`.pw` 維持異常，`.me` 維持停運。

通知 job 用 GitHub Actions 快取保存上次通知處理成功的狀態。首次執行或快取失效時，以這次檢查建立基準。HLS 來源從正常轉為失敗時建立「AniCat 來源功能異常」issue，已有同名未關閉 issue 時留言更新，全部監測來源恢復時留言並關閉。可用以下指令模擬通知，查看結果：

```bash
state="$(mktemp)"
printf '%s\n' '{"anime1.cc":true}' > "$state"
ANICAT_SOURCE_ALERT_DRY_RUN=1 ANICAT_SOURCE_HEALTH='{"anime1.cc":false}' \
  python3 .github/scripts/source_alert.py "$state"
```

GitHub 可能延後或略過排程，也會在公開 repo 超過 60 天沒有活動後自動停用排程。若標籤超過兩天未更新，先檢查 workflow 是否仍啟用與最近的部署結果。需要時執行 `gh workflow enable pages.yml`，再用 `gh workflow run pages.yml --ref main` 手動更新。 [GitHub 排程說明](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)

## 程式風格

- 使用型別註記，並讓 `pyright` standard 通過。
- 使用 `ruff format`，不要手動套不同格式風格。
- 避免過度抽象；等第三個 provider 或重複 pattern 明確出現再抽共用基底。
- 不用一個字母變數名，除非是非常局部且語意明確的數學/迭代場景。
- 不新增 license/copyright header。

## 文件更新規則

以下改動需要同步更新文件：

| 改動 | 需要更新 |
|---|---|
| 新 CLI 參數 | `README.md` 常用參數 / 常用指令 |
| 新支援來源 | `README.md` 支援來源 |
| 使用者可見 bug fix | PR 說明的 release note 摘要 |
| 新 release | 維護者於 release 前更新 `pyproject.toml`、`CHANGELOG.md`、`README.md` |

> 一般 PR 不需要直接修改 `CHANGELOG.md`。`CHANGELOG.md` 是 release artifact，由維護者在 RC / release 前根據已合併 PR 統一整理。

## Commit 與 PR

使用 Conventional Commits：

```text
feat: add anime1.pw direct source support
fix: reject invalid anime1.pw system paths
test: cover direct MP4 source selection
docs: refresh README installation guide
chore: prepare release candidate
refactor: split provider-specific extractors
```

PR 說明至少包含：

- 改了什麼
- 為什麼改
- 怎麼驗證
- 是否影響 CLI / README
- 是否需要 migration
- 使用者可見改動的 release note 摘要

## Release 流程

RC / release 前確認：

1. 更新 `pyproject.toml` 版本。
2. 更新 `CHANGELOG.md`。
3. 更新 `README.md` 的 release tag 安裝指令。
4. 跑完整品質門檻：

   ```bash
   uv run ruff format --check .
   uv run ruff check .
   uv run pyright
   uv run python -m unittest
   uv run python -m compileall src/anicat tests
   uv lock --check
   uv build
   ```

5. 需要時手動執行來源功能檢查。
6. Commit release prep。
7. 建立 tag，例如：

   ```bash
   git tag v0.2.0-rc.1
   git push origin main --tags
   ```

8. GitHub Release 勾選 pre-release（如果是 RC）。

版本規則：

- Git tag 使用 SemVer / RC 樣式：`v0.2.0-rc.1`
- Python package version 使用 PEP 440：`0.2.0rc1`

## 不要提交

- 下載下來的影片。
- `.part` 暫存檔。
- cookie、token、API key。
- 含短期簽名的完整真實 response。
- build/cache 產物，例如 `dist/`、`.ruff_cache/`、`__pycache__/`。

## 安全邊界

- 不繞過站方驗證或存取控制。
- 不提交可重放的私密 token / cookie。
- 不把 HLS playlist token 寫進 repo。
- 對外部來源的請求集中在 Pages 的來源檢查，預設 CI 使用離線測試。
