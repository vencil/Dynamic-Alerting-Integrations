---
title: "ADR-505: 只從 main 發布，核准一次才寫出正式內容"
tags: [adr, release, security]
audience: [platform-engineers]
lang: zh
id: ADR-505
tracking_kind: adr
status: accepted
created_at: 2026-12-27
updated_at: 2027-01-01
---

# ADR-505: 只從 main 發布，核准一次才寫出正式內容

> **Language / 語言：** **中文 (Current)** | [English](./505-releases-are-published-from-main-behind-one-approval.en.md)

## 狀態

**Accepted**（2026-12-27）

## 決策摘要

**發布只有一條流程：在 main 上手動啟動 `release.yaml`，它檢查 main、算出版號、建置、掃描並實際安裝一遍，全部通過後停下來等 owner 核准一次，才開始寫任何正式的東西。發布出去的內容對使用者是固定的：chart 記著映像的 digest，全部的 digest 列在一份已簽章的清單裡。**

## 名詞

| 名詞 | 意思 |
|---|---|
| digest | 映像內容的雜湊值；內容不同，digest 就不同。tag 只是可以改指別處的名字 |
| 候選 tag | 核准前唯一會寫進 registry 的 tag，形如 `candidate-<run>-<attempt>` |
| 演練 | 同一條流程，做到「裝得起來」就結束，什麼都不發布；每週自動跑一次 |
| keyless 簽章 | 用 GitHub 發給這次 workflow 的短期身分簽章，沒有長期金鑰要保管；驗證時比對的是「哪個 repo 的哪個 workflow、在哪個分支上」 |

## 背景

發布要產出 一組映像與 chart、一批下載檔（範圍見 [ADR-504](504-releases-share-one-date-version-that-is-stamped-at-build-time.md)）。由人推 git tag 啟動、一種東西一條流程時：

- 順序與「這次要發哪幾條」要靠人記。
- 品質檢查有一半在人的電腦上跑，沒有東西強制它真的跑過。
- 每條流程各自先發布再輪到下一條，其中一條失敗，外面就有一組互相配不起來的版本。
- 只有真的發布時才會走到發布步驟，壞了要到那天才知道。
- 推得動 tag 的人或權杖就能發布，沒有人再看一次。

## 決策

### 流程

| 階段 | 做什麼 | 會寫出什麼 |
|---|---|---|
| `plan` | 確認在 main 上、必要檢查全綠、核准設定沒被拿掉、文件沒有過期的「映像還沒有這個行為」註記；算出版號、組出發布說明 | 無 |
| `build` | 蓋上版號、建置 5 個映像、對每個平台掃漏洞 | 候選 tag |
| `charts` | 把通過掃描的 digest 寫進每個 chart 並打包；確認預設安裝用到的映像都匿名拉得到 | 無 |
| `assets` | 命令列工具、軟體物料清單、離線用的映像檔 | 無 |
| `install` | 在全新的 kind 叢集安裝要發布的那些 chart 檔，等每個 Pod 就緒 | 無 |
| `publish` | **等 owner 核准**；簽章、寫正式 tag、發布 chart 與 GitHub Release | 全部正式內容 |

只有 `publish` 有發布與簽章的權限。它最後才公開 GitHub Release，git tag 也在那時由 GitHub 建立，所以看得到 tag 就代表整組都在。

中途失敗時，同一次執行可以重跑 `publish`，它會認出已經寫好的部分。要改程式就重新啟動一次，舊的號碼作廢、不再使用。

### 掃描過的就是裝到的

映像要進到 `publish`，唯一的途徑是掃描步驟在每個平台都通過後寫下的 digest；建置步驟自己說的 digest 不會被採用。

發布的 chart 把這些 digest 記在 `Chart.yaml` 的 annotations。使用者沒有自己指定 digest、映像位置是官方的、tag 也是該版的預設值時，Pod 就用 digest 拉映像，之後有人改動 tag 也影響不到。換了 tag 或改用自己的鏡像站時不套用，因為那裡的 digest 可能不同。

### 發布說明

說明由每次變更各寫一個的片段檔（`changelog.d/`）組成。這一版的變更，就是上一版的 commit 裡沒有的那些片段。發布後用一個指令把已收錄的片段刪掉：全文已經在那一版的附檔裡，留著只會讓人誤改到不會再發布的文字。升級時使用者要動手的變更由作者標 `breaking: true`，排在說明最前面；全部變更放在附檔 `CHANGES.md`，與其他檔案一起簽章。

值得講大方向的那一版，在 `CHANGELOG.md` 寫一段：這一版的重點、升級前要做的事。它在發版前以一般的 PR 審查，發版時原文成為發布說明的開頭，所以同一份文字只寫一次。這時說明後面只接各類變更的數量，不相容變更的標題改列在 `CHANGES.md` 開頭，沒寫進那一段的變更仍然查得到。段落以版號為標題；標題是還沒發布的版號、卻不是正要發的這一版，流程就停下來，免得寫好的文字被漏掉。以修正為主的小版本可以不寫。

不論哪一種，核准的人在核准前看到的，就是會發布的文字。

### 驗證

每個映像、每個 chart、以及下載檔的雜湊清單都用 keyless 簽章，身分一律是：

```text
https://github.com/vencil/Dynamic-Alerting-Integrations/.github/workflows/release.yaml@refs/heads/main
```

這個身分裡沒有版號，單看簽章分不出「這是 2027.1.1」還是「把 2027.1.0 換個名字」。所以每一版另附 `release.json`，列出版號與全部 digest，並由同一份簽章涵蓋。`verify_release.sh` 會比對它的版號。

### 範例

`release_publish.py pin-charts` 在建置用的 checkout 裡，對蓋好版號的 chart 加上：

```yaml
annotations:
  release.dynamic-alerting.io/threshold-exporter: sha256:<64 個十六進位字元>
```

用這個 chart 算出來的 Pod：

| 安裝參數 | 映像 |
|---|---|
| （預設） | `ghcr.io/vencil/threshold-exporter:v<chart 的版號>@sha256:…` |
| `--set image.tag=<另一個 tag>` | `ghcr.io/vencil/threshold-exporter:<另一個 tag>` |
| `--set image.repository=registry.example.com/te` | `registry.example.com/te:v<chart 的版號>` |

## 後果與已知限制

- **核准擋的是誤發，不是惡意的寫入者。** GitHub 的套件權限不分 tag，能推分支的人可以寫一個 workflow 直接覆寫 registry 上的 tag。那樣的內容沒有 main 上 `release.yaml` 的簽章，chart 記的 digest 也不會指到它；但只用 tag、又不驗章的人擋不到。
- **核准與「發布後不可改」是 repo 設定，不在程式碼裡。** `plan` 每次會檢查核准設定，少了就停；GitHub Release 沒有設成不可改時只警告。
- **沒改的元件也要一起通過。** 任何一個映像有可修的高風險漏洞，整版都不能發。
- **「不相容」靠作者判斷。** 片段提到不相容或移除了東西，卻沒有明寫 `breaking`，檢查會擋；完全沒提的擋不到。
- **`CHANGELOG.md` 那一段漏寫了重要的變更，沒有檢查會擋。** 程式只保證不相容變更的數量與標題列得出來，寫得對不對由審查的人負責。
- **號碼會有空缺。** 寫到一半作廢的號碼直接跳過。
- **第一次發布某個映像時會停在 `charts`。** GitHub 把新套件預設為私有，要先手動改成公開。
- **等核准期間 main 改到 workflow 檔，就要重新啟動。** GitHub 不讓流程的權杖替這種 commit 建 Release；`publish` 在寫出任何東西之前先檢查，不會停在一半。
- **沒有修舊版的流程。** 只能從 main 發新版；要修已發布的問題，就是再發一版。

## 考慮過的替代方案

| 方案 | 為什麼不採用 |
|---|---|
| 推 tag 啟動 | 版號要由人決定並打對；tag 在檢查之前就存在，失敗後留下一個指向空殼的 tag |
| 合併「發版 PR」時自動發布 | 建置、掃描與安裝都在合併之後才開始，核准的時候還看不到結果 |
| 每次合併都自動發布 | 使用者分不出哪一版值得升級，資安公告也需要人決定公開的時間 |
| 每種東西一條流程、各自發布 | 見背景：失敗時外面會留下一組配不起來的版本 |
| 每一版都由人把變更濃縮成說明 | 變更少的時候，片段本身就讀得完，重寫一次只多了寫漏的機會 |
| 長期簽章金鑰 | 要保管、輪替、處理外洩；短期身分沒有東西可以外洩 |
| 只在發布說明列 digest，chart 仍用 tag | 照預設值安裝的人得不到保護 |

## 相關

- 流程：`.github/workflows/release.yaml`；發布程式 `scripts/tools/dx/release_publish.py`，檢查與版號 `scripts/tools/dx/release_plan.py`，說明 `scripts/tools/dx/release_notes.py`
- 測試：`tests/ops/test_release_workflow.py`（誰能發布、關卡有沒有被繞過）、`tests/dx/test_release_publish.py`（中斷後重跑）、`tests/helm/test_release_digest_pin.py`（上表）
- [ADR-504](504-releases-share-one-date-version-that-is-stamped-at-build-time.md)：版號與一起發布的範圍
- [ADR-400](400-oci-registry-over-chartmuseum.md)：映像與 chart 發布到哪裡
