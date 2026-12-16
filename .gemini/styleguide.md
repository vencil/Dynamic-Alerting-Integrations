# Gemini Code Assist 審查準則（Dynamic Alerting Integrations）

## 語言

所有 review 留言、摘要與回覆一律用**繁體中文**。程式碼、指令、檔名、識別字保持原文。

## 優先順序

先查「說的事是否為真、改的東西是否正確」，風格與命名其次。只留可以照著動手的 finding；沒有具體位置或具體反例的泛泛建議不要留。

## 文件（`docs/**/*.md`、`components/*/README.md`、`helm/*/README.md`）

<!-- 與 .coderabbit.yaml 的 path_instructions（&docs_claims）是同一段指示；改一邊要同步另一邊。 -->

這是給人讀的文件。請優先查「句子說的事是否為真」，文字風格其次：

1. 行為宣稱（結束碼、HTTP 狀態碼、「會擋／會拒／會失敗」、預設值、旗標）要對得上程式或設定；對不上時指出程式位置。改文件還是改程式由作者決定，不要只建議改字。
2. 「唯一／每個／一律／所有／完全／never／always」等絕對語氣要有依據；找得到反例就列出。
3. 中英兩份（`foo.md` 與 `foo.en.md`）的宣稱要一致；只改了其中一份時提醒另一份。
4. 引用 ADR、issue、其他文件的說法，要與被引用處的原文一致。
5. ADR 裡「被拒絕的替代方案」與當時的理由是歷史紀錄，不要要求改成現況。

## 程式與設定

- **Tenant-agnostic**：產品程式碼（Go、Python 工具、Helm chart）、PromQL、Rule Pack YAML 不得寫死特定 tenant id（例如 `db-a`），看到就標出來。測試資料（`*_test.go`、`test_*.py`、`tests/`、`testdata/`、`fixtures/`、`examples/`、promtool 測試輸入）不在此列，不要標。範圍以 `docs/internal/dev-rules.md` §2 與 `scripts/tools/lint/check_hardcode_tenant.py` 的排除規則為準。
- **生成物不手改**：`.claude/skills/`、`.claude/agents/` 由 `.agents/` 生成；`AGENTS.md` 只有 `BEGIN/END GENERATED SKILL INDEX` 之間是生成的。改生成物的 diff 要指出應改的 SSOT。
- **changelog**：未發布的變更寫在 `changelog.d/` 片段檔；直接在 `CHANGELOG.md` 的 `[Unreleased]` 新增條目是錯的。
- **工具輸出的字串**：`scripts/tools/**` 印給 operator 的字串沿用英文，不要建議翻成中文。
- **退出碼被管線遮蔽**：shell 裡 `cmd | head; echo $?` 讀到的是 `head` 的 rc；要 rc 的地方接了管線就指出來。

## 不需要留的

- docstring 覆蓋率：本 repo 沒有把它當閘門。
- 已由 pre-commit／CI 機械強制的格式問題（行尾空白、YAML 排版等）。
