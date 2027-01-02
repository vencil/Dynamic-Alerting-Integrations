# 審查準則

審這個 repo 的改動時查什麼、怎麼報。人、CodeRabbit、Claude 的 `/code-review` 與獨立審查的子代理都讀這一份；要改準則就改這裡。

哪些 PR 必須有獨立審查由程式決定：`python3 scripts/tools/dx/independent_review.py`。

## 怎麼報

- 留言用**繁體中文**；程式碼、指令、檔名、識別字保持原文。
- 先查「說的事是否為真、改的東西是否正確」，風格與命名其次。
- 每一則寫明：什麼輸入或狀態、得到什麼錯的結果、應該是什麼，附 `檔名:行號`。說不出具體失效情境的不要報。
- 先看呼叫端、測試與設定再下結論。有註解或 ADR 說明理由的刻意設計不是缺陷。
- 能執行就實際重現，並標明「已重現」或「只讀程式」。沒看到的檔案與路徑要列出來，不要讓人以為都看過。

## 依改動的檔案查

**Go、Python**
- 做的是不是這支 PR 說要做的事，有沒有多做或少做。
- 錯誤處理、邊界值、並行、輸入是空的或缺欄位時。
- 寫入端的 `Close()` 錯誤不能吞掉；唯讀端可以。

**Prometheus 規則（`rule-packs/`）**
- 比對、分組與 `for` 在缺資料、重啟、多實例、多叢集時會不會漏報或誤報。
- 新增 label 或改 label 來源：序列數會不會暴增。
- 改 severity 或告警名：抑制規則、路由、外部依名稱比對的設定要一起改。
- 改 recording rule 名：用到它的告警與 dashboard 要一起改。

**Helm 與 k8s**
- 改 label 或 selector：Service、ServiceMonitor、NetworkPolicy、Prometheus relabel 要一起改，漏了會靜默斷採集。
- 改 replica、resource、PVC：PDB、HPA、排程與容量。
- 加 capability 或放寬 securityContext：要有理由。
- 新增 ConfigMap／Secret 的鍵：使用端有沒有掛上。
- subchart 開關：RBAC、CRD、namespace 是否跟著。

**Vector／VRL**
- 刪改欄位或型別：下游的查詢、dashboard、告警誰在用；改名有沒有過渡。

**測試**
- 把修法還原時，新測試會不會轉紅。

## 文件（`docs/**/*.md`、`components/*/README.md`、`helm/*/README.md`）

這是給人讀的文件。請優先查「句子說的事是否為真」，文字風格其次：

1. 行為宣稱（結束碼、HTTP 狀態碼、「會擋／會拒／會失敗」、預設值、旗標）要對得上程式或設定；對不上時指出程式位置。改文件還是改程式由作者決定，不要只建議改字。
2. 「唯一／每個／一律／所有／完全／never／always」等絕對語氣要有依據；找得到反例就列出。
3. 中英兩份（`foo.md` 與 `foo.en.md`）的宣稱要一致；只改了其中一份時提醒另一份。
4. 引用 ADR、issue、其他文件的說法，要與被引用處的原文一致。
5. ADR 裡「被拒絕的替代方案」與當時的理由是歷史紀錄，不要要求改成現況。

## 程式與設定

- **Tenant-agnostic**：產品程式碼（Go、Python 工具、Helm chart）、PromQL、Rule Pack YAML 不得寫死特定 tenant id（例如 `db-a`），看到就標出來。測試資料（`*_test.go`、`test_*.py`、`tests/`、`testdata/`、`fixtures/`、`examples/`、promtool 測試輸入）不在此列，不要標。範圍以 `docs/internal/dev-rules.md` §2 與 `scripts/tools/lint/check_hardcode_tenant.py` 的排除規則為準。
- **生成物不手改**：`.claude/skills/`、`.claude/agents/`、`.cursor/skills/vibe-paths-*`、`.github/instructions/vibe-paths-*` 由 `.agents/` 生成；`AGENTS.md` 只有 `BEGIN/END GENERATED SKILL INDEX` 之間是生成的。改生成物的 diff 要指出應改的 SSOT。
- **changelog**：未發布的變更寫在 `changelog.d/` 片段檔；`CHANGELOG.md` 只寫每一版的重點，把單項變更加進去是錯的。
- **工具輸出的字串**：`scripts/tools/**` 印給 operator 的字串沿用英文，不要建議翻成中文。
- **退出碼被管線遮蔽**：shell 裡 `cmd | head; echo $?` 讀到的是 `head` 的 rc；要 rc 的地方接了管線就指出來。

## 不需要留的

- docstring 覆蓋率：本 repo 沒有把它當閘門。
- 已由 pre-commit／CI 機械強制的格式問題（行尾空白、YAML 排版等）。
