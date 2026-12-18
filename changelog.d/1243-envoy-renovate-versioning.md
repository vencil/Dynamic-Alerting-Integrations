---
section: Security
topic: security-supply-chain
issues: [1243]
created: 2026-12-18T00:09:59+00:00
---
- **federation-gateway 的 Envoy 升到 `distroless-v1.38.9`，並修好 Renovate 對 Envoy 從不提 tag 升級的問題（chart 0.12.3；[#1243](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1243)）**：Renovate 的 docker versioning 不認 `distroless-v` 開頭的 tag，Envoy 因此只有 digest 刷新、沒有任何版本升級提案，也沒有警告，釘版落後 9 個 patch。現在 Envoy 改用只認 distroless 版號的 regex versioning；新增守衛：每個由 Renovate custom regex manager 以 docker datasource 管理的映像，其目前 tag 都必須能被生效中的 versioning 解析（刻意浮動的 tag 要明列）。chart 拿掉只是重述 `image.tag` 的 appVersion，`app.kubernetes.io/version` 標籤改由 `image.tag` 推出（值不變，仍是 `v1.38.9` 這種形式；首尾非英數字元會去掉，自訂 tag 也產生合法標籤值），README 不再手抄版號；federation-e2e 的 VictoriaLogs 模式 compose 也納入部署版比對，`make renovate-fixup` 一併改寫。libc6 CVE-2026-136270 在 v1.38.9 仍在，要等上游。
