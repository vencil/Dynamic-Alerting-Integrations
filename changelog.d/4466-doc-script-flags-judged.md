---
section: Fixed
topic: ci
issues: [4466]
created: 2026-12-05T12:15:38+00:00
---
- **文件裡直接跑 repo 腳本的命令也對它自己的 argparse 驗旗標（lint；[#4466](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4466)）**：`cli-contract-check` 過去不判不在 COMMAND_MAP 的 `python3 scripts/…/<x>.py`，[GitOps CI 整合](docs/scenarios/gitops-ci-integration.md) §6 的 `assemble_config_dir.py` 範例因此沿用已移除的 `--validate`。現在這類命令（含 `python3 -m scripts.…`、`./scripts/…/x.py`、會展開的 `$(…)` 與 `sh -c` 裡的）在命令位置、腳本走得到 `parse_args` 時，對它自己的 parser 判定（V1／V2；fenced 另跑 V5）。單引號或跳脫的 `$(…)`、`echo python3 …`、散文裡的裸路徑不是命令、不執行；引號內或跳脫的 `'('`、`\|` 是值，不切開命令。擷取在子行程（暫存 cwd、不跑 `atexit`）跑到第一個 `parse_args`；擷取與 V5 解析期間 audit hook 拒絕寫檔（V5 可寫暫存 cwd）、啟動行程（`git rev-parse` 除外）與連線——防誤傷，不是安全邊界。擷取失敗與 V5 途中失聯一律結束碼 2 並點名腳本；`check-cli-default-drift` 共用同一擷取，早退分流一致。範例已改成現行旗標；§6 補一句：`--output` 子目錄裡的殘留檔同樣計入租戶唯一性。
