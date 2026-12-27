---
section: Changed
topic: exporter
issues: [4742]
breaking: true
created: 2026-12-13T02:51:11+00:00
---
- **⚠️ breaking：`merged_hash` 每個閾值只算一個值（exporter、tenant-api `/effective`、`/simulate`、`da-guard effective`；[ADR-201](docs/adr/201-conf-d-defaults-are-inherited-level-by-level.md) §7；[#4742](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4742)）**：同一個閾值在不同層用新舊兩種名稱寫（例如根目錄 `mysql_threads_running`、子目錄 `mysql_cpu`），或排程（帶 `default:` 的 mapping）疊在下層的 mapping 上時，`merged_hash` 只算勝出那一層寫的那一份，與 `/metrics` 送出的形狀相同；改一個已被蓋掉的舊名稱值不再讓雜湊變、也不再被記成 applied。仍照寫下的值與 YAML 型別計算（`80` 與 `"80"` 不同），不看 `expires:`。所有入口算出同一個值。其他租戶的 `merged_hash` 不變。遷移：含上述寫法的租戶升級後雜湊會變，升級前以 `tenant-verify --expect-merged-hash` 拍的快照會對不上；升級後、下一次改設定前重拍快照（`da-tools tenant-verify --all --json`）。
