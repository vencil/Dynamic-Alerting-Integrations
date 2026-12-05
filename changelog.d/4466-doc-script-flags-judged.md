---
section: Fixed
topic: ci
issues: [4466]
created: 2026-12-05T12:15:38+00:00
---
- **文件裡直接跑 repo 腳本的命令也對它自己的 argparse 驗旗標（lint；[#4466](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4466)）**：`cli-contract-check` 過去不判不在 COMMAND_MAP 的 `python3 scripts/…/<x>.py`，於是 [GitOps CI 整合](docs/scenarios/gitops-ci-integration.md) §6 的 `assemble_config_dir.py` 範例沿用已移除的 `--validate`、照抄就 rc 2。現在這類命令（含 `python3 -m scripts.…`、`./scripts/…/x.py`、會展開的 `$(…)` 與 `sh -c` 裡的命令）在命令位置、解析後仍在 checkout 的 `scripts/` 下、腳本走得到 `parse_args` 時，就對它自己的 parser 判定：行內範例驗旗標（V1／V2），fenced 命令另把整組 argv 交給 parser（V5）。`echo python3 …`、單引號的 `$(…)` 與雙引號內跳脫的 `\$(…)`、散文裡的裸路徑不是命令、不執行（已知缺口：引號外的 `\$(…)` 仍會執行）；沒建 `ArgumentParser`（含子類別）的腳本也不執行。其餘的在子行程（cwd 為暫存目錄、不跑 `atexit`）跑到第一個 `parse_args`，每次擷取與 V5 解析各一個子行程，Windows 上可用；寫絕對路徑的副作用**不**被隔離。擷取失敗（例外、`parse_args` 前非零結束、`os._exit`／signal、逾時）與 V5 途中失聯一律結束碼 2 並點名腳本（含 COMMAND_MAP 子命令，其非零結束過去只揭露）；V5 時 `type=` 拋的一般例外只計數揭露。範例已改成現行旗標；§6 補一句：`--output` 子目錄裡的殘留檔同樣計入租戶唯一性。
