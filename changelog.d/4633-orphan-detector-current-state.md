---
section: Changed
topic: tenant-api
issues: [4633]
created: 2026-12-07T00:00:00+00:00
---
- **⚠️ breaking：orphan detector 只看 conf.d 當下宣告了誰，空的租戶檔不再讓它的租戶算活著（tenant-api；[#4633](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4633)）**：讀得到、但沒宣告任何租戶的租戶檔（空檔、`tenants: {}`、被截斷的檔），之前會依檔名，以及本程序先前看過它宣告的租戶，把那些租戶當成還在。這讓判定跟著程序跑了多久而變：重啟前已截斷的多租戶檔，重啟後才被報出來；以清空檔案來退租的租戶，它的 token 則永遠不會被報出來，而這正是這張安全網要抓的情況。現在空的租戶檔不宣告任何租戶，與 threshold-exporter 的讀法一致：它的租戶若還有 token 或 subset 紀錄，`tenant_api_federation_orphaned_tokens`／`tenant_api_federation_orphaned_subset_files` 會算進去並出 WARN，重啟前後相同。讀不到的租戶檔照舊讓該輪不判。偵測器仍只警告、不撤銷；runbook 改為撤銷前先確認租戶確實已退租，而不是檔案被誤截斷。
