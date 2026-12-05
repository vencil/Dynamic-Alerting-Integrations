---
section: Fixed
topic: ci
issues: [4466]
created: 2026-12-05T12:15:38+00:00
---
- **文件裡直接跑 repo 腳本的命令也對它自己的 argparse 驗旗標（lint；[#4466](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4466)）**：`cli-contract-check` 過去只判 `da-tools <子命令>` 與 COMMAND_MAP 內腳本的寫法，不在 COMMAND_MAP 的 `python3 scripts/…/<x>.py` 一律不判（`scripts/tools/` 底下的只揭露，`scripts/ops/` 的連揭露都沒有），於是 [GitOps CI 整合](docs/scenarios/gitops-ci-integration.md) §6 的 `assemble_config_dir.py` 範例沿用已移除的 `--validate`、照抄就 rc 2。現在這類命令（含 `python3.11`、`python3 -m scripts.…`、直接執行 `./scripts/…/x.py`、`$(…)` 裡的命令）只要路徑在 checkout 裡找得到、腳本會走到 `parse_args`，就以同一套 V1／V2／V5 判定；原始碼沒有 `ArgumentParser` 的腳本不執行、只揭露，載入崩潰則結束碼 2；範例已改成現行旗標。§6 另補一句：`--output` 子目錄裡的殘留檔同樣算殘留、計入租戶唯一性。
