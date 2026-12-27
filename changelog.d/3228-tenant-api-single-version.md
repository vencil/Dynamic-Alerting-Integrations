---
section: Fixed
topic: tenant-api
issues: [3228]
created: 2026-10-21T16:53:59+00:00
---
- **tenant-api chart：不覆寫 image 時部署的是缺 flag 的舊 binary（[#3228](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3228)）**：`Chart.yaml` 的 `appVersion` 停在 2.7.0，預設 image 因此是 `tenant-api:v2.7.0`，而 chart 2.9.24 的 template 會傳 `--generator-socket` 等那版 binary 沒有的 flag。現在 `appVersion` 與 `version` 相同，預設 image 就是與 chart 同一次發布建出的 `tenant-api:v<version>`；兩者不相等時 `tests/helm/test_image_tag_derivation.py` 會 fail。
