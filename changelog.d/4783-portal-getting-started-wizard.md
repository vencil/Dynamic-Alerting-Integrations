---
section: Changed
topic: portal
issues: [4783, 4839]
created: 2026-12-13T17:33:53+00:00
---
- **入門工具收成一支入門精靈（portal；[#4783](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4783)）**：「入門精靈」改成先問角色（租戶／平台工程師／領域專家）、再問目標，角色與 Hub 首屏同一份來源（`tool-registry.yaml` 的 `roles:`，名稱、說明與圖示一致；[#4839](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4839)），給出一到三個要開的工具或文件，勾選完成的步驟記在瀏覽器裡；平台工程師的目標涵蓋部署型態（從零部署、接上既有 Prometheus／Alertmanager、匯入既有規則、多叢集、GitOps）。入門總覽（雙路徑）、架構問答、入職清單三支併入它並自 Hub 移除；舊連結 `?component=master-onboarding`／`architecture-quiz`／`onboarding-checklist` 會轉到入門精靈（前兩者直接帶到平台工程師的目標）。原本指向不存在文件的連結一併修正。
