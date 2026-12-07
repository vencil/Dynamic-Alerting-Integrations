---
section: Fixed
topic: da-tools
issues: [4640]
created: 2026-12-07T06:38:53+00:00
---
- **`patch-config` 的 kubectl 錯誤訊息不再把控制字元送進終端，並說明是哪一種失敗（da-tools；[#4640](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4640)）**：kubectl 失敗時，先前 `ERROR:` 那一行帶著 kubectl 原樣的 stderr，含控制字元（可清畫面、改視窗標題）與連不上叢集時 client-go 先印的 log 行。現在控制字元換成 `?`、log 行拿掉，並在前面標出種類（連不上、沒有回應、沒有認證、kubeconfig 不能用、RBAC 拒絕）；叢集自己拒絕的回答不加標示。409（ConfigMap 已被改過）與 exporter 回 404 只讀叢集的回答行，credential plugin 印在前面的字不再被當成叢集的回答。讀取失敗不再說「步驟可能已套用」。kubectl 改由與其他工具相同的地方啟動。`patch-config` 結束碼不變。另外 kubectl 回報 422 的寫法（`The <Kind> "<name>" is invalid`、`The request is invalid`）現在認作叢集的回答：`cutover-tenant` 某一步收到 422 時改為 exit 1（cutover 失敗），先前誤判成「沒有回答」而 exit 2。
