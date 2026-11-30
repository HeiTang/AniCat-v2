# Changelog

## Unreleased

## 0.5.0

### Added

- CLI 與桌面版新增 `anime1.one` 單集和整季下載，自動展開分頁並將 HLS 轉存為 MP4。
- `anime1.one` 單集網址加 `#other` 可選分流 2，輸出以 ` [other].mp4` 結尾。只有預設分流時會回退，並以 ` [other fallback].mp4` 結尾。這兩種輸出都能與預設檔案並存。
- 官網由 GitHub Pages 發布，README 與官網顯示每日來源首頁連線檢查結果。

### Changed

- README 與官網標示 `anime1.me` 停運，依賴該站目錄的 `anicat search` 目前無法使用。

## 0.4.0

### Added

- 新增桌面下載介面、FFmpeg 自動定位與安裝引導。
- 新增 anime1.cc／anime1.in HLS 與 AES-128 下載、分段完整性、片長及全片解碼驗證。
- 新增 `website/` 靜態介紹與使用說明，可在本機預覽。
- 新增 GitHub Actions 桌面打包，產出 macOS（Apple Silicon、Intel）與 Windows（x64）的 ZIP。

### Changed

- 開發與 CI 改用 uv；PyPI distribution 命名為 anicat。

## 0.3.0 - 2026-08-19

### Added

- 新增 `anicat search KEYWORD` 子指令：查詢 Anime1 目錄索引並印出可直接下載的分類 URL，不必自行到網站複製網址；結果以 Rich table 呈現，URL 欄位固定寬度確保任何終端寬度都不會被裁切。
- 新增 `anicat.catalog` 模組（`fetch_catalog` / `search_catalog` / `parse_catalog`）與 `AnimeEntry` model，並由 root package re-export `AnimeEntry`。

### Changed

- 省略必要參數時的互動提問邏輯抽成共用 helper，`anicat` 與 `anicat search` 行為一致：TTY 下提問，非互動環境直接回報 usage error 而非卡住。

### Fixed

- `anime1.me` 的 `?cat=N` 分類 URL 先前被判定為不支援，但那正是 Anime1 目錄索引使用的連結形式；現已與 `anime1.pw` 的判斷邏輯一致。
- `__version__` 停留在 `0.1.0` 而 package 已是 `0.2.0`，導致 `anicat --version` 回報錯誤版本；並新增測試比對 distribution metadata 防止再次漂移。

## 0.2.0 - 2026-05-25

### Added

- 支援 `anime1.pw` 單集、`?cat=` 分類頁與 slug 分類頁下載；此來源直接解析頁面 MP4 source，沿用現有 Range 續傳下載流程。

### Changed

- `anime1.pw` 頁面解析改用 GET 抓取 HTML，避免依賴 WordPress / Cloudflare 對 POST 頁面請求的相容行為。
- direct video parser 會優先選擇 `video/mp4` source；若頁面提供多個 source 會記錄 warning。

### Fixed

- 分類頁 HTML 無法解析出 episode link 時改為回報 `ParseError`，避免 selector 失效時 silent 回傳 0 集。

## 0.1.0 - 2026-05-24

### Added

- 採用 `src/` layout 與 `anicat` CLI entry point。
- 支援單集、季度、多 URL 下載。
- 支援併發下載、`.part` 續傳、原子寫入與安全檔名。
- 支援 Rich 多任務進度列、`--verbose/-v`、`--quiet/-q`。
- 支援 `-V/--version` 顯示 CLI 版本。
- 支援 `--connect-timeout` 分別控制連線與讀取逾時。
- 支援 stream 中斷後 Range retry，並使用 `If-Range` / `Content-Range` 保護 append 正確性。
- 支援 server 忽略 Range request 時重置單檔進度，不讓總進度倒退。
- 提供 typed Python API：`from anicat import AniCatService, DownloadOptions`。
- 新增 Anime1 integration smoke test scaffold，預設略過，手動以 `ANICAT_RUN_INTEGRATION=1` 啟用。

### Changed

- 以 Poetry 管理 package 與 dev tooling。
- 統一專案預設值與常數來源，降低 magic numbers。
- 併發下載改為每個 worker thread 重用一個 HTTP client/session，降低 connection pool 浪費。
- 強化 Anime1 `Set-Cookie` fallback parser，支援 comma-joined header 與 `expires` 內含逗號的情境。
- 移除 `lxml` 必要依賴，改用 BeautifulSoup 的標準 `html.parser` fallback，降低 Windows 安裝失敗機率。
- README 改為繁體中文產品導向文件。

### Quality

- 加入 Ruff format/check、Pyright standard、unittest、compileall、Poetry check。
- 加入 GitHub Actions Python 3.12 / 3.13 matrix 與 Poetry cache。
- 加入 pre-commit local hooks，與 CI 品質門檻保持一致。
