---
section: Fixed
topic: rule-packs
issues: [3976]
created: 2026-12-13T07:38:42+00:00
---

- **⚠️ breaking：JVM heap 告警改讀最滿的長壽命 heap 空間（rule pack；[#3976](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3976)）**：`tenant:jvm_memory_used:percent` 不再把 Micrometer 的各 heap pool 加總後相除，改成逐 pool 以自身上限相除、排除配置用的 pool（名稱含 eden／survivor／young／nursery，不分大小寫），取最滿的那個，再取每個租戶最滿的 JVM。原因是各 pool 上限加總不等於 heap 上限：Parallel GC 預設旗標下舊讀法到 OutOfMemoryError 都到不了 95（`-XX:NewRatio=1` 時連 80 都到不了），old generation 滿到只剩 Full GC 時也只讀約 61%；OpenJ9 balanced 舊讀法只到 26.5%。新讀法在這兩者上都會在 OutOfMemoryError 前到 95（JDK 21 與 Semeru 21／OpenJ9 0.63 合成負載實測）。讀數意義從「整體 heap 的百分比」變成「長壽命空間的百分比」：Serial／Parallel 上 old generation 的上限固定，存活資料超過它的大半時就會到 80，即使整體 heap 看起來還有空間——這是 old generation 快滿的容量警訊。沒有 `id` 標籤、整體 heap 只有一條 series 的 client_java／jmx_exporter ≥ 1.0 讀法不變。已知限制：Shenandoah（83.5%／91.3%）與 OpenJ9 gencon（92.3%）在到 95 之前就 OutOfMemoryError，critical 參考值 95 不會響，warning 80 會。`jvm_memory` 的「聚合錯誤」blocker 解除，回到「可攜，待驗證」，仍由 operator 供給，平台不預設出貨。
