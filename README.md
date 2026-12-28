<p align="center">
  <img src="website/assets/anicat-logo-readme.svg" alt="AniCat 主 Logo：橘白像素貓" width="160" height="160">
</p>

<h1 align="center">AniCat-v2</h1>

<p align="center">貼上 Anime1 網址，把單集或整季存成 MP4。</p>

<p align="center"><strong><a href="#下載桌面-app">下載桌面版</a></strong> · <a href="#安裝命令列版">安裝命令列版</a></p>

<br>

<div align="center">
  <table>
    <thead>
      <tr>
        <th align="center" valign="middle">來源</th>
        <th align="center" valign="middle">狀態</th>
        <th align="center" valign="middle">下載</th>
        <th align="center" valign="middle" title="備註"></th>
      </tr>
    </thead>
    <tbody>
      <tr>
        <td align="center" valign="middle"><code>anime1.one</code></td>
        <td align="center" valign="middle"><img align="absmiddle" src="https://heitang.github.io/AniCat-v2/status/anime1.one.svg" alt="anime1.one 功能檢查狀態"></td>
        <td align="center" valign="middle">單集、整季</td>
        <td align="center" valign="middle">—</td>
      </tr>
      <tr>
        <td align="center" valign="middle"><code>anime1.cc</code></td>
        <td align="center" valign="middle"><img align="absmiddle" src="https://heitang.github.io/AniCat-v2/status/anime1.cc.svg" alt="anime1.cc 功能檢查狀態"></td>
        <td align="center" valign="middle">單集、整季</td>
        <td align="center" valign="middle">—</td>
      </tr>
      <tr>
        <td align="center" valign="middle"><code>anime1.in</code></td>
        <td align="center" valign="middle"><img align="absmiddle" src="https://heitang.github.io/AniCat-v2/status/anime1.in.svg" alt="anime1.in 功能檢查狀態"></td>
        <td align="center" valign="middle">單集、整季</td>
        <td align="center" valign="middle">—</td>
      </tr>
      <tr>
        <td align="center" valign="middle"><code>anime1.pw</code></td>
        <td align="center" valign="middle"><img align="absmiddle" src="https://heitang.github.io/AniCat-v2/status/anime1.pw.svg" alt="anime1.pw 異常"></td>
        <td align="center" valign="middle">—</td>
        <td align="center" valign="middle">目前轉往其他站，直連 MP4 無法使用</td>
      </tr>
      <tr>
        <td align="center" valign="middle"><code>anime1.me</code></td>
        <td align="center" valign="middle"><img align="absmiddle" src="https://heitang.github.io/AniCat-v2/status/anime1.me.svg" alt="anime1.me 停運"></td>
        <td align="center" valign="middle">—</td>
        <td align="center" valign="middle">2026/11/27 22:04<br><a href="https://discord.com/channels/313613999029747712/314761296618717194/1575874872448516179">停運公告</a></td>
      </tr>
    </tbody>
  </table>
  <p><a href="https://github.com/HeiTang/AniCat-v2/actions/workflows/pages.yml"><img src="https://heitang.github.io/AniCat-v2/status/checked-at.svg" alt="最近一次來源功能檢查的實際時間（台灣時間）"></a></p>
</div>

## 特色

- **單集與整季下載**：貼上網址即可下載，也能一次貼上多個網址。

- **併發下載**：用 `--concurrency` 控制同時下載數，整季下載更有效率。

- **Rich 多任務進度列**：顯示整體下載量、速度、完成集數，以及目前下載中的單檔進度。

- **下載續傳**：直接 MP4 中斷後可從暫存檔接續下載。


## 安裝方式

選下列其中一種方式即可使用。開發環境請見 [CONTRIBUTING.md](CONTRIBUTING.md#開發環境)。

### 下載桌面 App

到 [GitHub Releases](https://github.com/HeiTang/AniCat-v2/releases/tag/v0.5.0) 下載對應 macOS 或 Windows 的 ZIP，完整解壓縮後開啟 AniCat。

### 安裝命令列版

準備 Git 與 [uv](https://docs.astral.sh/uv/getting-started/installation/)，在終端機執行：

```bash
uv tool install "git+https://github.com/HeiTang/AniCat-v2.git@v0.5.0"
anicat --help
```

## 使用方法

```text
anicat "<URL>" ["<URL>" ...] [OPTIONS]
anicat search [<關鍵字>]
```

### 網址範例

桌面版可直接貼網址，命令列版用 `anicat "<URL>"`。要下載整季，請貼有列出各集的頁面網址，AniCat 會下載該頁目前列出的集數。

| 來源 | 單集下載 | 整季下載 |
|---|---|---|
| `anime1.one` | `https://anime1.one/202624348-10008000` | `https://anime1.one/202624348/` |
| `anime1.cc` | `https://anime1.cc/663170897-01-0169` | `https://anime1.cc/663170897/` |
| `anime1.in` | `https://anime1.in/2023-xian-ni-10142000` | `https://anime1.in/2023-xian-ni/` |
| `anime1.pw`（目前不可用） | `https://anime1.pw/349` | `https://anime1.pw/?cat=60`、`https://anime1.pw/<slug>` |
| `anime1.me`（目前不可用） | `https://anime1.me/15651` | `https://anime1.me/?cat=1935`、`https://anime1.me/category/<slug>` |

`anime1.one` 的單集網址可加 `#other` 選分流 2，檔名以 ` [other].mp4` 結尾。頁面沒有分流 2 時會回退到預設播放器，檔名以 ` [other fallback].mp4` 結尾。

- 多 URL 批次下載：

    ```bash
    anicat "https://anime1.in/2023-xian-ni-10142000" "https://anime1.cc/663170897-01-0169"
    anicat "https://anime1.in/2023-xian-ni-10142000,https://anime1.cc/663170897-01-0169"
    ```

### 搜尋作品

`anicat search` 目前只支援 `anime1.me` 的作品目錄。

```bash
anicat search 碧藍之海
```

輸出範例：

```text
 Title                        Episodes · Season                   URL
 ─────────────────────────────────────────────────────────────────────────────────────
 GRAND BLUE 碧藍之海 第三季   連載中(07) · 2026 夏                https://anime1.me/?cat=1935
 GRAND BLUE 碧藍之海 第二季   1-12 · 2025 夏 · 悠哈璃羽           https://anime1.me/?cat=1708
 碧藍之海                    1-12 · 2018 夏 · 悠哈璃羽&西農YUI    https://anime1.me/?cat=388

+ 3 result(s)
```

目錄與來源可用時，把搜尋結果中的網址接在 `anicat` 後即可下載整季。

### 常用參數

- anicat --help

    | 參數 | 說明 | 預設值 |
    |---|---|---|
    | `-o`, `--output DIR` | 指定輸出資料夾 | `./Anime1_Download` |
    | `-c`, `--concurrency N` | 併發下載數 | `3` |
    | `--timeout SECONDS` | HTTP 讀取逾時秒數 | `30` |
    | `--connect-timeout SECONDS` | HTTP 連線逾時秒數 | `10` |
    | `--retries N` | HTTP 與串流中斷重試次數 | `3` |
    | `--chunk-size BYTES` | 下載分塊大小 | `524288` |
    | `--overwrite` | 覆寫已完成的同名檔案 | `False` |
    | `--no-resume` | 刪除既有暫存檔，重新下載 | `False` |
    | `--no-progress` | 關閉進度列 | `False` |
    | `-v`, `--verbose` | 顯示診斷 log；`-vv` 顯示 HTTP retry/debug 細節 | `False` |
    | `-q`, `--quiet` | 只保留錯誤等級 log，下載摘要仍會輸出 | `False` |
    | `-V`, `--version` | 顯示版本後離開 | - |

- anicat search --help

    | 參數 | 說明 | 預設值 |
    |---|---|---|
    | `KEYWORD` | 比對動畫標題的子字串，不分大小寫 | - |
    | `-v`, `--verbose` | 顯示診斷 log | `False` |
    | `-q`, `--quiet` | 只保留錯誤等級 log | `False` |

## 進階說明

### Python API

除了 CLI，AniCat-v2 也提供 typed package API：

```python
from pathlib import Path

from anicat import AniCatService, DownloadOptions

options = DownloadOptions(output_dir=Path("./Anime1_Download"))
service = AniCatService(options)

episode_urls = service.collect_episode_urls(["https://anime1.in/2023-xian-ni-10142000"])
reports = service.download_many(episode_urls)
```

用 Python 搜尋 `anime1.me` 的作品目錄。

```python
from anicat import Anime1Client
from anicat.catalog import fetch_catalog, search_catalog

with Anime1Client() as client:
    matches = search_catalog(fetch_catalog(client), "碧藍之海")

for entry in matches:
    print(entry.title, entry.url)
```

### Exit Codes

| Code | 意義 |
|---|---|
| `0` | 全部下載成功，或目標檔案已存在而略過 |
| `1` | 至少一個 URL 失敗、沒有找到任何集數，或搜尋沒有相符項目 |
| `2` | CLI 使用方式或參數錯誤，例如沒有輸入 URL |

## 貢獻

歡迎任何形式的貢獻！請先閱讀 [CONTRIBUTING.md](CONTRIBUTING.md) 以了解專案規範與流程。

## License

本專案採用 GPL-3.0 License，詳見 [LICENSE](LICENSE) 文件。
