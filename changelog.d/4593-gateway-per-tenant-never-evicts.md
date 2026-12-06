---
section: Changed
topic: federation
issues: [4593]
created: 2026-12-06T14:35:56+00:00
---
- **gateway 的每租戶限流不再逐出租戶（helm/federation-gateway 0.11.0；[#4593](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4593)）**：Envoy 以 LRU 保存每個 key 的 bucket，沒有過期，被逐出的 key 回來時拿到滿的 bucket。先前每租戶的上限是 1024，低於平台的支援規模，活躍租戶一多，每租戶限流就無聲放鬆。現在每租戶的表固定為 uint32 最大值：它的 key 是驗過簽章的 tenant_id，而 tenant-api 只替存在的租戶簽發（[#4601](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4601)），記憶體只隨租戶數成長（每個約 433 B）。`rateLimit.perToken.maxDynamicDescriptors` 4096 → 65536，語意改為記憶體預算（穩態約 28 MB）。⚠️ breaking：`rateLimit.perTenant.maxDynamicDescriptors` 已移除，仍設定時（含 `--reuse-values` 帶入的舊值）render 失敗：從自己的 values 刪掉；若只是 `--reuse-values` 帶進來的舊值，改用 `--reset-then-reuse-values`。⚠️ 上線順序：先升級到含 #4601 的 tenant-api，等一個 token 效期（預設 4 小時）或撤銷在那之前簽出的 token，再升級 gateway——在那之前，admin 權限範圍內任何形似租戶的名字都能簽到 token，而 gateway 不檢查租戶存在，這些 token 到期前各自佔一個 bucket。
