---
section: Changed
topic: rule-packs
issues: [1177, 4900, 5014]
breaking: true
created: 2026-11-17T13:30:00+00:00
---
- **⚠️ `ContainerCrashLoop` 也涵蓋重啟迴圈，改為每租戶一條（rule-packs；[#1177](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1177)）**：除了處於 `CrashLoopBackOff` 的容器，任一小時內重啟 ≥3 次、最近 20 分鐘內仍有重啟的容器也算（含 OOM 造成的重啟）；條件成立後保持 30 分鐘（一小時／(3 − 1)），所以週期固定且短於 30 分鐘、落在每小時 2–3 次邊界的迴圈也只發一次，不會每個週期解除再通知（[#4900](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4900)、[#5014](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5014)）。補上兩個缺口：容器跑一陣子才崩潰或被 liveness probe 殺掉時，等待狀態撐不到 30 秒，以前整個迴圈都不發；真實 crash loop 中容器每次短暫 Running 都讓告警解除再觸發。加上 `keep_firing_for: 10m`，最後一次重啟後最多約 60 分鐘解除。週期 30 分鐘以上的慢迴圈任何一小時都湊不到 3 次，不會觸發；一陣重啟之後再零星重啟一次不會再通知。依設計會定期退出的容器（restartPolicy Always）每小時 ≥3 次也會觸發，可用 maintenance 或關閉 `container_crashloop` 處理。重啟數取 kube-state-metrics 一小時內的實際增量（不外插、KSM 副本不重複計、計數倒退時只計倒退後）。值是處於崩潰迴圈的容器數。**Breaking**：不再帶 `namespace`、`reason` label；以 `reason="CrashLoopBackOff"` 做的 matcher 請改用 `alertname="ContainerCrashLoop"`，但它也會涵蓋新的重啟判斷，既有 silence 請重新評估範圍。
