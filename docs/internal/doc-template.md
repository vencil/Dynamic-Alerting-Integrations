---
title: "文件撰寫規範"
tags: [internal, dx]
audience: [all]
version: v2.9.0
lang: zh
---

# 文件撰寫規範

給在 `docs/` 新增或修改文件的人：檔頭怎麼寫、yaml 範例與引用要怎麼標、哪些檢查會擋。

| 我要做什麼 | 看哪裡 |
|---|---|
| 新增一份文件 | [新增文件的步驟](#1-新增文件的步驟) |
| 在文件裡放 yaml 範例 | [yaml 區塊](#3-yaml-區塊) |
| 貼出 repo 內某個檔案的片段 | [引用來源檔](#4-引用來源檔quote) |
| 寫「目前發布的映像還是舊行為」 | [自動化檢查](#5-自動化檢查) |

## 1. 新增文件的步驟

1. 開頭放 frontmatter：

   ```yaml {.illustrative reason="Markdown 文件的 frontmatter（含前後兩條 --- 分隔線），由 mkdocs 讀，不是 YAML 設定檔"}
   ---
   title: "文件標題"
   tags: [tag1, tag2]
   audience: [platform-engineer]
   version: v2.9.0
   lang: zh
   ---
   ```

   - `version` 填**已發布**的平台版本，不是開發中的版本。之後由發版流程統一更新。
   - `audience` 常用值：`platform-engineer`（平台工程、SRE、DevOps）、`tenant`（租戶業務系統負責人）、`domain-expert`（DBA 等領域專家）、`all`。
2. 標題下面用 1–3 句說：這頁幫誰做什麼、什麼時候看。
3. 對外文件：
   - 重新產生文件地圖：`python3 scripts/tools/dx/generate_doc_map.py --generate --lang all`。
   - 加進 `mkdocs.yml` 的 `nav`；英文版加進 `nav_translations`。

   `docs/internal/**` 不用做這一步。
4. 跑 `make lint-docs`。

## 2. 寫法

- 中文為主，檔名 `foo.md`；英文版是 `foo.en.md`。技術名詞與產品名保留英文。`docs/internal/**` 只寫中文。
- 依讀者要做的事組織，不依時間或 PR。先結論後理由，短句。
- 不用推銷語言，見 [`dev-rules.md`](dev-rules.md) 第 6 條。
- `docs/` 內互連用相對路徑；連到 `docs/` 以外的檔案用 GitHub 絕對網址。
- 程式算得出來的數字、清單、版本不要抄進文件，寫來源檔或指令。
- **給客戶看的指令用 da-tools 映像**（`docker run ghcr.io/vencil/da-tools:<ver> <子命令>`）；`python3 scripts/tools/...` 只寫在本地開發或 CI 的段落。

## 3. yaml 區塊

文件裡每個 `yaml` 區塊都會用真正的讀者檢查，因為使用者會照抄。沒有標示時當成 conf.d 讀；讀不了就報錯，要你在語言後面用大括號說明它是什麼：

| 這個區塊是 | 寫成 |
|---|---|
| 租戶設定（conf.d） | ```` ```yaml {.confd} ```` |
| Kubernetes manifest | ```` ```yaml {.k8s} ```` |
| Helm values | ```` ```yaml {.helm-values} ```` |
| Prometheus 規則／Prometheus 設定／Alertmanager 設定 | `{.prom-rules}`／`{.prometheus}`／`{.alertmanager}` |
| 故意寫錯、讀得進來但不合規的例子 | `{.confd .expect-invalid}` |
| 故意寫到讀不進來的例子 | `{.confd .expect-refused=<錯誤種類>}` |
| repo 內某個檔案的片段 | `{.quote src="<路徑>"}`，見[下一節](#4-引用來源檔quote) |
| 都不是，不要檢查 | `{.illustrative reason="<理由>"}`，理由必填 |

- 一個區塊示範多個檔時，每個檔的第一行寫 `# conf.d/db-a.yaml` 這種註解。**註解要以檔名開頭**才會切檔。
- 反例與正確的寫法要拆成兩個區塊。
- 範例裡的憑證一律寫 Secret 參照，反例也一樣。

完整規則在 `scripts/tools/_lib_doc_yaml_inventory.py` 的檔頭。

## 4. 引用來源檔（`.quote`）

貼出 repo 內某個檔案的片段時，標上 `.quote`。檢查會逐行比對，來源檔改了就會紅。任何語言的區塊都能用：

````markdown
```yaml {.quote src="rule-packs/threshold-registry.yaml"}
  mysql_connection_usage_percent:
    pack: mariadb
    value: 80
```
````

- 要貼整個檔或一整段時，用 `pymdownx.snippets`（`--8<--`）轉嵌，就沒有第二份。`.quote` 用在要省略中間幾行的時候。
- `src` 是從 repo 根目錄算起的路徑，不能是 Markdown 檔或 symlink。片段在來源檔出現多次時，加 `anchor="<只出現一次的字串>"` 指定位置。
- 內容要跟來源**逐字相同**。只能整塊一起調整縮排，不能加自己的說明。
- 省略中間幾行時，在該處寫一整行 `# ...`（或 `// ...`、`-- ...`、`; ...`）。
- `foo.md` 與 `foo.en.md` 的 `.quote` 要一起改。
- 沒標 `.quote` 的引用不會被檢查。

完整規則在 `scripts/tools/lint/check_doc_quotes.py` 的檔頭。

## 5. 自動化檢查

`make lint-docs` 跑大部分檢查。容易漏的幾項：

| 情況 | 要做的事 | 誰在擋 |
|---|---|---|
| 新文件沒有 frontmatter | 補上（只檢查有沒有，不逐欄驗） | CI 的 `add_frontmatter.py --check` |
| 新的對外文件沒有進文件地圖 | 重新產生 | `doc-map-check` |
| 改了對外文件的 h2／h3 標題 | 同一個 commit 改 `.en.md`。⚠️ 只暫存中文檔時，本地 hook 不會跑 | `bilingual-structure-check`（CI） |
| 寫了「已發布的映像還是舊行為」 | 加過期標記（見下） | `image-caveat-check` |

**過期標記**：文件合併後就發布，da-tools 映像要等下一個 `tools/v*` tag。要提醒讀者手上的映像還是舊行為時，在同一段（表格則同一列）加上 `<!-- image-caveat: vX.Y.Z -->`，版號寫那顆舊映像的。程式碼區塊裡的註記，把標記放在區塊結束的下一行。新映像發布時檢查會紅，提醒你拿掉或改寫那段話。
