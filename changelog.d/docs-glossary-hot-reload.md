---
section: Fixed
topic: docs
issues: []
created: 2026-12-27T14:59:53+00:00
---
- **術語表更正 Hot-Reload、ConfigMap、維護模式與 N:1 Tenant Mapping（docs、portal）**：只有就地變更掛載的目錄時才不必重啟；用 Helm chart 部署時，改設定會滾動重啟 Pod，租戶設定放在名稱帶內容雜湊的 ConfigMap，不是共用一個 `threshold-config`。維護模式不是讓告警全部停掉，整座叢集停擺這類少數告警照常觸發。多個 namespace 算成同一個租戶時，除了資料庫指標的 relabel 設定，Kubernetes 告警另外要在 `namespace_tenants:` 宣告。文件站與首頁的描述改成和 README 同一句定位，不再寫「企業級」。
