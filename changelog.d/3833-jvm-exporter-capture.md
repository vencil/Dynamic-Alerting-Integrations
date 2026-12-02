---
section: Changed
topic: rule-packs
issues: [3833]
created: 2026-12-02T22:41:13+00:00
---
- **⚠️ breaking：JVM pack 改由釘住的 prometheus/client_java 1.10.0 與 Micrometer 1.17.2 核對，不再讀 jmx_exporter 1.0 以前的名稱（rule-packs；[#3833](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3833)）**：記憶體規則只讀 `jvm_memory_used_bytes`／`jvm_memory_max_bytes`，presence 也只認 `jvm_memory_used_bytes`；仍用 jmx_exporter javaagent 1.0 以前（只輸出 `jvm_memory_bytes_*`）的租戶，宣告了 jvm 就會觸發 `TenantExporterAbsent`，升到 1.0 以上即可（1.0 起與 client_java 同名）。metric-dictionary 拿掉 `jvm_memory_bytes_used`。實測修正 GC 時間佔比：Micrometer 把 G1 的 Remark／Cleanup 暫停記在 `jvm_gc_concurrent_phase_time_seconds{gc="G1 Concurrent GC"}`（JDK 21：次數＝Remark＋Cleanup、時間＝兩者暫停時間），規則原本只讀 `jvm_gc_pause_seconds`，Micrometer 的 G1 JVM 讀數偏低；現在兩者都計入，與 client_java 的 `jvm_gc_collection_seconds{gc="G1 Concurrent GC"}` 一致，Micrometer 1.11 以上的 G1 租戶 `JVMHighGCPause` 可能比先前早觸發（1.11 以前那個指標沒有 `gc` label，讀數照舊偏低）。threshold registry 新增 `jars:`（應用程式 classpath 上的函式庫，以 Maven 座標加 sha256 釘住；capture 下載後比對），rule pack 檔頭與 ALERT-REFERENCE 由它列出。
