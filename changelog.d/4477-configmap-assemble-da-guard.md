---
section: Changed
topic: confd-family
issues: [4477]
created: 2026-12-07T02:10:00+00:00
---
- **⚠️ BREAKING：`make configmap-assemble` 改寫 ADR-042 的切片，Python 組裝器移除（[#4477](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4477)）**：這個 target 改跑 `da-guard confd-split`，產出由單一 `.build/threshold-config.yaml` 改為 `.build/threshold-config/configmaps.yaml`（不可變切片）與 `values.yaml`（`thresholdConfig.configMaps`）。`scripts/ops/configmap_assemble.py`（含 `--output` 與 `--split-dir`）已刪除；範例樹的拒絕（`ALLOW_SAMPLE_CONFDIR=1` 放行）移到 `scripts/ops/configmap_assemble.sh`。重複租戶、做不成 key 的路徑、沒有整棵讀到的樹、沒有設定檔照舊拒收；1 MiB 的總量上限改為單檔 512 KiB；不再經 kubectl。遷移：套用步驟改為先 `kubectl apply --server-side --force-conflicts -f .build/threshold-config/configmaps.yaml`，再以 `values.yaml` 跑 `helm upgrade`；Vector 的 log-projection 與 `patch_config.py` 破窗仍需單一 ConfigMap（見 [GitOps 部署 §3](docs/integration/gitops-deployment.md#3-configmap-assembly)）。
