---
section: Fixed
topic: portal
issues: []
created: 2026-12-27T05:02:36+00:00
---
- **互動工具裡指向文件的連結不再 404**：工具首頁的「入門指南」、「場景」，以及平台 Demo 與部署配置精靈完成頁的連結，原本指向不存在的位址；首頁其餘文件連結在 `da-portal` 映像裡會跳回首頁。現在一律連到文件站或 GitHub 的完整網址，「場景」移除。「Operator 設定精靈」原本以文字指向一份不存在的文件，改成連到 Prometheus Operator 整合頁。文件裡「1 分鐘試用 try-local」的說法改成實際情形：第一次要先 build，之後約 3 分鐘看到告警。
