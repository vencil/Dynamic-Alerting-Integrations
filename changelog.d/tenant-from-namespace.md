---
section: Changed
topic: rule-packs
issues: []
breaking: true
created: 2027-01-02T08:20:00+00:00
---
- **資料庫規則包認得你原本就在抓的 exporter，租戶由 `namespace` 決定**：以前 exporter 一定要由名為 `tenant-exporters` 的抓取 job 抓、並在抓取時寫上 `tenant`，規則包才讀得到。現在任何 job 抓到的序列，只要帶 `namespace`、而那個 namespace 屬於某個租戶（conf.d 的 `namespace_tenants:`，沒宣告就是同名租戶），就會判斷。已經照舊做法接好的不用改；blackbox 探測、不在租戶 namespace 的 exporter、跨叢集送到中央的資料，仍然要用 `tenant-exporters`。
  - **升級後可能開始收到新的告警**：租戶 namespace 裡你自己抓的 exporter，以及自己送出 `jvm_*`、`nginx_*` 的應用，以前沒有判斷，現在會。
  - **其他 job 的序列上自己帶的 `tenant` 不再採信，那些序列也不讀。** 用別的 job 名稱、自己在抓取時寫 `tenant` 的，把 job 改名為 `tenant-exporters`，或拿掉寫 `tenant` 的那一步。
  - 不彙總的告警（例如 `RedisDown`）會多帶原序列的 `namespace`，`job` 是你自己的 job 名稱。
  - 同一台 exporter（`namespace` 與 `instance` 都相同）被兩個 job 抓時只算一次，以 `tenant-exporters` 的為準。
  - 跨叢集聯邦：中央的 `match[]`（或邊緣的 remote write 規則）的排除名單要加上 `tenant:exporter_namespace:info`，見[跨叢集接入](docs/integration/federation-integration.md#步驟-3把資料送到中央)。邊緣有載入全部規則包而沒加的，中央的資料庫規則會評估失敗。
  - threshold-exporter 停掉時，租戶對照沿用停掉前的內容，資料庫掛掉仍然會告警。
