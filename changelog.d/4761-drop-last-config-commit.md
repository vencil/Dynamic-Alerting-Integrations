---
section: Removed
topic: portal
issues: [4761]
breaking: false
created: 2026-12-13T04:30:00+00:00
---
- **⚠️ breaking：移除租戶元資料的 `last_config_commit`（portal、tools）**：`platform-data.json` 的 `tenant_metadata.<tenant>.last_config_commit` 與 Tenant Manager 卡片上的「提交哈希」列一併移除。這個值是生成檔案當下的 HEAD；在功能分支上生成、squash 合併後，它指向 main 上不存在的 commit，也不代表最後一次改動該租戶設定的 commit。tenant-api 一直沒有提供它，所以接 tenant-api 的 Tenant Manager 本來就不顯示這一列，只有靜態 fallback 顯示過錯的值。自行 mount 的舊版 `platform-data.json` 仍帶這個欄位時不會出錯，只是不再顯示；重新 `make platform-data` 後欄位消失，舊檔在 `--check` 下會判為過期。
