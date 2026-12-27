---
section: Fixed
topic: rule-packs
issues: [3928, 3976]
breaking: true
created: 2026-11-15T05:44:17+00:00
---

- **⚠️ breaking：JVM heap 告警改讀最滿的長壽命 heap 空間（rule pack；[#3928](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3928)、[#3976](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3976)）**：`tenant:jvm_memory_used:percent` 原本逐 series 相除、取最滿的一條，而 Micrometer（Spring Boot Actuator）每個 heap pool 一條 series，Parallel／Serial 因此長期被正常就接近滿的 Eden、Survivor 撐在 90% 以上。現在排除配置用的 pool（名稱含 eden／survivor／young／nursery，不分大小寫），只讀存放存活物件的 pool，各自除以自己的上限，取最滿的 pool，再取每個租戶最滿的 JVM。影響：Parallel／Serial 的 `JVMMemoryPressure` 會少響，「Old Gen 滿、Eden 空」仍會響；G1 照舊讀 Old Gen；分代 ZGC 與分代 Shenandoah 不再讀年輕代；OpenJ9 balanced 照實讀。沒有 `id` 標籤、整個 heap 只有一條 series 的 client_java／jmx_exporter ≥ 1.0 讀法不變。已知限制：Shenandoah、OpenJ9 gencon，以及部分負載下的 Serial，在讀數到 95 之前就 OutOfMemoryError，critical 參考值 95 不會響。`jvm_memory` 仍由 operator 供給，平台不預設出貨。
