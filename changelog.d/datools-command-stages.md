---
section: Changed
topic: tools
issues: [4777]
created: 2026-12-14T09:00:00+00:00
---
- **da-tools 命令只剩一套分組：客戶旅程階段；`--help`、README §4 與 CLI Reference 都從同一張表產生（tools；[#4777](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4777)）**：⚠️ `da-tools --help` 的版面改了：命令改依十個旅程階段（Discover、Onboard、Validate、Cutover、Operate、Tune、GitOps、Migrate、Decommission、Bridge）分組，每組標題附一句這個階段在做什麼，取代原本依存取方式與元件分的那幾組（Prometheus API、配置生成、文件系統、Operator、Federation、Guard 等）；解析 `--help` 輸出的腳本要跟著改。`components/da-tools/app/entrypoint.py` 的 `STAGES` 與每個命令的 `stage` 是分組的唯一來源，`scripts/tools/dx/generate_datools_command_docs.py` 由它產生 README §4 的總覽表與各階段命令表（用途就是 `--help` 那一行），並依階段重排 [CLI Reference](docs/cli-reference.md) 的命令章節；pre-commit 以 `--check` 擋手改與漂移（`make datools-command-docs` 重新產生）。README 刪掉「典型負責角色」與「最小參數」兩欄與版本徽章；CLI Reference 刪掉與命令詳解重複、分類也不同的「命令分類」一節，角色表改為直接連到各命令。`migrate` 的說明行改寫成它現在實際做的事。
