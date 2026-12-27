---
title: "ADR-504: 所有發布物共用一個日期版號，建置時才蓋上"
tags: [adr, release, versioning]
audience: [platform-engineers]
version: v2.9.0
lang: zh
id: ADR-504
tracking_kind: adr
status: accepted
created_at: 2026-12-27
updated_at: 2026-12-27
---

# ADR-504: 所有發布物共用一個日期版號，建置時才蓋上

> **Language / 語言：** **中文 (Current)** | [English](./504-releases-share-one-date-version-that-is-stamped-at-build-time.en.md)

## 狀態

**Accepted**（2026-12-27）

## 決策摘要

**每次發布的 5 個映像與 3 個 Helm chart 共用一個日期版號 `YYYY.M.N`，從同一個 commit 建置。原始碼裡不寫版號，一律寫 `0.0.0-dev`；發布時由 `stamp_release.py` 把它整個換成真版號，再開始建置。**

## 名詞

| 名詞 | 意思 |
|---|---|
| 佔位版號 | `0.0.0-dev`，原始碼裡所有「這裡要填發布版號」的地方都寫它 |
| 蓋章 | 發布時在建置用的那份 checkout 裡，把佔位版號換成真版號；結果不 commit |
| 從 git 安裝的 chart | 不發布到 registry、由使用者 checkout 後直接安裝的 chart，例如 `helm/vector`、`helm/federation-reconciler` |

## 背景

各元件自己有版號時，使用者要先知道哪一版的 chart 配哪一版的映像、工具與畫面，而這份對照沒有任何地方能保證是對的。

把真版號寫進原始碼還有第二個問題：同一個數字散在 chart、程式常數、安裝指令與畫面資料裡，每次發布都要全部改一遍，漏一處就會叫使用者安裝不存在的版本。改版號的程式得為每一處寫一條比對規則，新增一處就要記得新增一條。兩次發布之間更麻煩：原始碼已經往前走，裡面的版號卻仍指著上一版。

## 決策

### 版號

格式是 `YYYY.M.N`：西元年、月份（不補零）、當月第幾次發布（從 0 起）。例如 2027 年 1 月的第一次發布是 `2027.1.0`，同月第二次是 `2027.1.1`。它是合法的語意化版號（SemVer），Helm 要求 chart 版號必須如此；月份補零（`2027.01.0`）就不是，所以不補。

版號只表示先後，不表示相容性。有沒有不相容的變更，看該版的發布說明。

### 一起發布的範圍

| 種類 | 內容 |
|---|---|
| 映像 | `threshold-exporter`、`da-tools`、`da-portal`、`tenant-api`、`recipe-preview` |
| chart | `threshold-exporter`、`da-portal`、`tenant-api` |

八項每次都一起發布，沒有改動的也發。從 git 安裝的 chart 不在內：它們沒有發布這個動作，各自保有自己的版號，並且只能引用已經發布的映像。

三個發布的 chart 只支援從 registry 安裝。原始碼裡的 chart 指向 `v0.0.0-dev` 映像，那個映像不存在；本機開發用自己建的映像覆寫。

### 蓋章

`stamp_release.py` 不維護檔案清單：git 追蹤的檔案裡含有佔位版號的，就是要蓋的檔案。它比對完整的版號，`10.0.0-dev` 或 `0.0.0-dev.1` 不會被改到。測試、ADR、內部文件與 changelog 會談到佔位版號本身，所以整個目錄略過。

文件網站從 main 部署，讀者需要能照抄的指令，因此部署前以 `--last-release` 蓋上最近一次發布的版號。

### 範例

原始碼裡的 `helm/tenant-api/Chart.yaml`：

```yaml {.quote src="helm/tenant-api/Chart.yaml"}
version: 0.0.0-dev
appVersion: "0.0.0-dev"
```

蓋章並打包（節錄最後一行輸出）：

```console
$ python3 scripts/tools/dx/stamp_release.py 2027.1.0
stamped 2027.1.0: … place(s) in … file(s)
$ helm package helm/tenant-api
Successfully packaged chart and saved it to: …/tenant-api-2027.1.0.tgz
```

同一份 checkout 再蓋一次會被拒絕，避免把兩個版號混在一起：

```console
$ python3 scripts/tools/dx/stamp_release.py 2027.1.1; echo "rc=$?"
ERROR: no file holds 0.0.0-dev: this tree was stamped already; check out the commit again
rc=1
```

## 後果與已知限制

- **不能回到較小的主版號。** `2027.x` 之後，`3.0.0` 對 Helm 與所有比較版號的工具來說都是降級。
- **沒有改動的元件也會有新版。** 升級時要看發布說明才知道哪個元件真的變了；換來的是只需要記一個版號。
- **在 GitHub 上直接讀 main 的文件，安裝指令會是 `0.0.0-dev`。** 要照抄的人看文件網站，或看該版 tag 的發布說明。
- **從原始碼執行 `da-tools init` 會產生裝不起來的專案**，因為它寫入的 chart 與映像版號不存在。程式會印出警告但不拒絕，讓開發與測試仍可使用。
- **每個會產出東西的發布步驟都要先蓋章。** 漏了蓋章，產出的檔名就是 `0.0.0-dev`，發布步驟找不到這一版的檔案而失敗，不會發出去。

## 考慮過的替代方案

| 方案 | 為什麼不選 |
|---|---|
| 延續語意化版號（`3.0.0`） | 每次都要有人判斷該升哪一位；八項製品各有各的使用者，一個數字無法同時對每一項說明相容性 |
| 各元件各自的版號 | 就是背景裡的對照問題：組合數隨元件增加，沒有人測過每一種 |
| 發布前開一個 PR 把真版號寫進原始碼 | 合併後到下次發布之間，原始碼的版號一直是舊的；而且每次發布多一次人工合併 |
| 列出要蓋章的檔案，逐檔寫規則 | 新增一處版號就要同時新增規則，漏了不會有錯誤，只會發出舊版號 |
| 建置時用 `helm package --version` 等參數帶入 | 只蓋得到 chart 自己的兩個欄位；安裝指令、程式常數與畫面資料仍要另外處理 |

## 相關

- 程式：`scripts/tools/dx/stamp_release.py`；佔位版號的定義：`scripts/tools/_lib_compat.py` 的 `DEV_VERSION`
- 測試：`tests/dx/test_stamp_release.py`（列出一定要被蓋到的檔案）
- 文件網站部署：`.github/workflows/mkdocs-deploy.yaml`
- [ADR-400](400-oci-registry-over-chartmuseum.md)：映像與 chart 發布到哪裡
- [ADR-505](505-releases-are-published-from-main-behind-one-approval.md)：發布的流程、核准與簽章
