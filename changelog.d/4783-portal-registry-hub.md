---
section: Changed
topic: da-portal
issues: [4783]
created: 2026-12-13T10:44:43+00:00
---
- **`docs/assets/tool-registry.yaml` 成為唯一工具清單，Hub 的數字全由資料算出（da-portal；[#4783](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4783)）**：build 由 registry 為每個工具產生 entry（`file:` 改為相對 repo 根的真實路徑），`tools/portal/manifest.json`、`entries/*.entry.jsx` 與 `make sync-tools` 移除；Hub 與 loader 改讀 build 寫出的 `dist/tool-registry.json`。
  ⚠️ image 不再帶 `/assets/tool-registry.yaml`：自訂工具清單改 mount `/usr/share/nginx/html/assets/dist/tool-registry.json`（只能隱藏或改寫已 build 的工具），helm `customData` 不覆蓋 `dist/`。
  Hub 的工具數、Rule Pack 數、流程數由 registry、`platform-data.json`、`flows.json` 算出，版本徽章與沒有資料來源的「CLI Tools」數字移除；flows.json 步驟的 `component` 欄改由 lint 拒絕。
