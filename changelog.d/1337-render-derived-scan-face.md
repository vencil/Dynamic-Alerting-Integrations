---
section: Security
topic: security-supply-chain
issues: [1337]
created: 2026-12-12T10:30:00+00:00
---
- **夜掃第三方 matrix 的比對基準改為 chart 實際 render 出的映像（[#1337](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1337)）**：先前「部署面」是讀 `helm/*/values*.yaml` 再加一支掃 template 文字的 regex，兩者都只看得到寫在預期位置的 ref。現在 chart 這一半改由 `helm template` render 決定（預設值、每份 `values-*.yaml`，以及 tenant-api 不設 `gitRepoUrl` 的形狀，套用與 kube-linter 相同的 render 基準），k8s/ manifest 仍由抽取器讀。另加下列守衛：values 裡任何第三方 pin 都必須出現在某次部署 render，若某個 pin 的開關在預設值與每份 `values-*.yaml` 都是關的就轉紅；template 宣告的每個容器都必須在某次 render 中出現，避免有分支從未被檢查；`ci/*.yaml` 的 render 不得帶出部署 render 沒有的第三方映像；chart template 不得寫死映像，`image:` 的 repository、tag、digest 都必須來自 template action，render 出的映像若用了 chart values 裡沒有的 repository（例如在 template 裡用 printf 組出來），也會被擋下。這些測試沒有 helm 時直接失敗、不跳過。
