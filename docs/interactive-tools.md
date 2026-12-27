---
title: "互動式工具"
tags: [interactive, tools]
audience: [all]
version: v2.9.0
lang: zh
---

# 互動式工具

> **Language / 語言：** **中文 (Current)** | [English](./interactive-tools.en.md)

不用安裝，在瀏覽器裡就能試算閾值、檢查設定、預覽告警。

- **第一次來**：開[入門精靈](assets/jsx-loader.html?component=wizard&lang=zh)，選角色與目標，它會告訴你接下來開哪幾個。
- **想逛全部**：開[互動工具中心](interactive/index.html?lang=zh)，可依角色篩選，也有分步的引導流程。
- **知道要哪個**：從下表直接點。

## 全部工具

<!-- 下表由 docs/assets/tool-registry.yaml 產生：改那份檔後跑 `make portal-reference`。 -->
<!-- TOOLS_START -->
### 部署

| 工具 | 給誰 | 做什麼 |
|---|---|---|
| [入門精靈](assets/jsx-loader.html?component=wizard&lang=zh) | 所有人 | 選角色與目標，取得接下來該開的一到三個工具或文件，並記下進度 |
| [Rule Pack 選擇器](assets/jsx-loader.html?component=rule-pack-selector&lang=zh) | 平台工程師、領域專家 | 勾選你用的技術，得到該啟用的 Rule Pack 與設定 |
| [CI/CD 導入精靈](assets/jsx-loader.html?component=cicd-setup-wizard&lang=zh) | 平台工程師 | 四步產生 CI/CD 管線設定與 da-tools init 命令 |
| [Rule Pack 矩陣](assets/jsx-loader.html?component=rule-pack-matrix&lang=zh) | 平台工程師、領域專家 | 並排比較所有 Rule Pack |
| [容量規劃器](assets/jsx-loader.html?component=capacity-planner&lang=zh) | 平台工程師 | 依租戶數與 Rule Pack 估算需要的資源與成本 |
| [依賴圖](assets/jsx-loader.html?component=dependency-graph&lang=zh) | 平台工程師、領域專家 | 看 Rule Pack 之間的依賴關係 |
| [部署配置精靈](assets/jsx-loader.html?component=deployment-wizard&lang=zh) | 平台工程師 | 依你的環境產生部署用的 Helm values |
| [RBAC 設置精靈](assets/jsx-loader.html?component=rbac-setup-wizard&lang=zh) | 平台工程師 | 產生權限檔 _rbac.yaml：誰能看、誰能改哪些租戶 |
| [Operator 設定精靈](assets/jsx-loader.html?component=operator-setup-wizard&lang=zh) | 平台工程師 | 產生與 Prometheus Operator 整合的設定 |

### 設定

| 工具 | 給誰 | 做什麼 |
|---|---|---|
| [YAML 語法檢查器](assets/jsx-loader.html?component=playground&lang=zh) | 租戶、平台工程師 | 貼上租戶 YAML，檢查語法與結構，語法錯誤附行號 |
| [Rule Pack 細節](assets/jsx-loader.html?component=rule-pack-detail&lang=zh) | 平台工程師、領域專家 | 每個 Rule Pack 的規則數，並連到告警參考與原始規則 |
| [閾值計算器](assets/jsx-loader.html?component=threshold-calculator&lang=zh) | 租戶、領域專家 | 從歷史數值的百分位推出 warning 與 critical 閾值 |
| [配置模板庫](assets/jsx-loader.html?component=template-gallery&lang=zh) | 租戶、平台工程師 | 可直接複製的租戶設定範本，依 Rule Pack 或情境挑選 |
| [告警路由追蹤精靈](assets/jsx-loader.html?component=routing-trace&lang=zh) | 平台工程師 | 輸入一條告警，看它在 Alertmanager 會走到哪個收件者 |
| [Simulate 預覽工具](assets/jsx-loader.html?component=simulate-preview&lang=zh) | 租戶、平台工程師 | 預覽租戶設定與各層預設值合併後的結果；要先把平台的模擬 API 接上才能用 |
| [告警規則建構精靈](assets/jsx-loader.html?component=alert-builder&lang=zh) | 租戶、平台工程師 | 四步組出一條 Prometheus 告警規則 |
| [自訂告警 Recipe 建構器](assets/jsx-loader.html?component=recipe-builder&lang=zh) | 租戶、平台工程師 | 填表產生租戶自訂告警，不必會寫 PromQL |
| [通知模板編輯器](assets/jsx-loader.html?component=notification-previewer&lang=zh) | 租戶、平台工程師 | 預覽告警在 Slack、Email、PagerDuty、Teams、Webhook 的樣子 |
| [配置差異檢視器](assets/jsx-loader.html?component=config-diff&lang=zh) | 平台工程師 | 比較兩份租戶設定，列出改了什麼 |
| [YAML 結構探索器](assets/jsx-loader.html?component=schema-explorer&lang=zh) | 平台工程師、領域專家 | 查租戶 YAML 能寫哪些鍵、每個鍵收什麼值 |
| [配置 Lint 報告](assets/jsx-loader.html?component=config-lint&lang=zh) | 租戶、平台工程師 | 對租戶設定跑最佳實踐檢查 |
| [租戶自助入口](assets/jsx-loader.html?component=self-service-portal&lang=zh) | 所有人 | 一頁完成：檢查設定、預覽哪些告警會觸發、看通知送給誰 |
| [租戶管理器](assets/jsx-loader.html?component=tenant-manager&lang=zh) | 租戶、平台工程師 | 查看所有租戶、修改告警閾值、管理群組與批次操作 |
| [存取報告試算](assets/jsx-loader.html?component=access-report-dryrun&lang=zh) | 平台工程師 | 改權限設定前，先看某個租戶的存取權會怎麼變（不會套用） |

### 監控

| 工具 | 給誰 | 做什麼 |
|---|---|---|
| [健康儀表板](assets/jsx-loader.html?component=health-dashboard&lang=zh) | 租戶、平台工程師 | 用模擬資料看健康儀表板長什麼樣：單一租戶，或整個平台 |
| [告警噪音分析器](assets/jsx-loader.html?component=alert-noise-analyzer&lang=zh) | 平台工程師、領域專家 | 分析告警紀錄，找出太吵的告警 |
| [平台 Demo](assets/jsx-loader.html?component=platform-demo&lang=zh) | 所有人 | 不用叢集，照著走一遍平台的工作流程（預錄輸出） |
| [多租戶閾值比較](assets/jsx-loader.html?component=multi-tenant-comparison&lang=zh) | 平台工程師、領域專家 | 比較各租戶的閾值，找出明顯偏離的 |
| [閾值熱圖](assets/jsx-loader.html?component=threshold-heatmap&lang=zh) | 平台工程師、領域專家 | 用熱圖看各租戶閾值的分布 |

### 排錯

| 工具 | 給誰 | 做什麼 |
|---|---|---|
| [CLI 互動場](assets/jsx-loader.html?component=cli-playground&lang=zh) | 平台工程師 | 選 da-tools 命令、填參數，得到可直接貼上的指令 |
| [遷移模擬器](assets/jsx-loader.html?component=migration-simulator&lang=zh) | 平台工程師 | 貼上既有的 PromQL 告警，預覽改成租戶 YAML 的樣子 |
| [告警時間線重播](assets/jsx-loader.html?component=alert-timeline&lang=zh) | 租戶、領域專家 | 播放一段指標變化，看告警何時觸發、去重與解除 |
| [PromQL 測試器](assets/jsx-loader.html?component=promql-tester&lang=zh) | 平台工程師、領域專家 | 輸入 PromQL，用模擬資料預覽結果，並看 Rule Pack 是否已經有這條查詢 |

### 參考資料

| 工具 | 給誰 | 做什麼 |
|---|---|---|
| [平台術語表](assets/jsx-loader.html?component=glossary&lang=zh) | 所有人 | 搜尋平台名詞的白話解釋 |
<!-- TOOLS_END -->

評估是否採用平台的決策者，另有[採用效益試算器](assets/jsx-loader.html?component=roi-calculator&lang=zh)。

## 用之前要知道

- **檢查通過不等於已生效**。YAML 語法檢查器只看語法與結構，少數寫法與平台的判斷不同；設定是否生效，以 `da-tools validate-config` 與 threshold-exporter 為準。
- **多數工具只在瀏覽器裡執行**，資料不會送出，也不會改到你的環境；畫面上的健康狀態與查詢結果是模擬的。
- **租戶管理器、存取報告試算、Simulate 預覽工具要連後端**。公開網站上沒有後端，想試用真的租戶管理器，照 [try-local](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/try-local/README.md) 在本機啟動。

## 放到自己的環境

| 你想要 | 怎麼做 |
|---|---|
| 在內網或離線環境開這些工具 | 跑 da-portal 映像，見[快速試用](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/da-portal/QUICKSTART.md) |
| 正式環境，含租戶管理器 | 用 [`tenant-api` chart](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/helm/tenant-api/README.md)，它已包含 Portal |
| 修改工具，在本機預覽 | 在 repo 裡跑 `make portal-image && make portal-run`，開 `http://localhost:8080` |
