---
section: Fixed
topic: da-tools
issues: []
created: 2026-12-12T11:11:41+00:00
---
- **`check-alert` 與 `offboard` 不再以子字串比對租戶 id（da-tools）**：`check-alert` 先前除了 `tenant`／`instance` label 相等之外，還接受 `tenant in str(labels)`，查 `tenant-1` 會把 `tenant-10` 的告警回報成 firing；現在只認這兩個 label 的值完全相等。`offboard` 找其他設定檔與 conf.d 殘留舊檔（`_groups.yaml` 等）裡的引用時，先前同樣是子字串，下架 `t-1` 會把只提到 `t-10`、`t-1-replica` 的檔列為引用；現在租戶 id 前後不能接英數或 `-` 才算一次引用（`tenant="t-1"`、`t-1.yaml` 照樣算）。
