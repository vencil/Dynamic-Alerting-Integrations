---
section: Fixed
topic: dx
issues: [5164]
created: 2026-12-25T09:50:00+00:00
---
- **`make setup` 能從頭跑完（[#5164](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5164)）**：chart `mariadb-instance` 的兩個密碼預設是空的而腳本沒給，MariaDB 起不來；`kubectl apply` 整個 `k8s/03-monitoring/` 又會因為裡面的 Grafana dashboard（`*.json`）以非零結束。現在由腳本產生密碼（重跑時沿用既有的，它們在資料磁碟裡），監控堆疊只套用 `*.yaml`。另外支援兩種過去起不來的主機：只有 cgroup v1 的，以及代理綁在本機 loopback 的 Linux 主機（節點拉不到映像，改由主機拉好再匯入，Docker 要用 containerd image store；這時 Grafana 不裝 VictoriaLogs 外掛）。
