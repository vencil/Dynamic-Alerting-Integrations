---
section: Changed
topic: confd-family
issues: [4682]
breaking: true
created: 2027-01-02T13:00:00+00:00
---
- **conf.d 的鍵與值不再接受換行與控制字元（da-guard、tenant-api、da-tools；[#4682](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4682)）**：這種值印進報告或 log 時，會偽造出一整行。租戶 id、閾值鍵與值、`_metadata` 等欄位都算（`_domain_policy.yaml` 除外），tab 與 U+2028／U+2029 也算；`da-guard` 與 `validate-config` 報 `control_character`，tenant-api 拒絕寫入。**升級前請先跑新版的 `da-tools validate-config --config-dir <你的 conf.d>`，把報出來的字元從鍵或值裡拿掉**，常見的是 `owner: |` 這種寫法（結尾的換行也算），改成一行即可。仍然可以有換行與 tab 的有：通知模板（`title`、`text`、`html`、PagerDuty 的 `description`）、`tls_config` 的 `ca`／`cert`／`key`，以及 `oauth2` 的 `client_certificate_key`。exporter 照常載入既有的檔案，只記 WARN；tenant-api 的批次修改、自訂告警與路由編輯，不會因為檔案裡原有的這種值被擋；整份覆寫會。
