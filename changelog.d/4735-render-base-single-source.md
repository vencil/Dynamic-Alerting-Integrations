---
section: Changed
topic: ci
issues: [4735]
created: 2026-12-13T09:00:00+00:00
---
- **render chart 的 lint 與測試改用同一份 render 基準（[#4735](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4735)）**：tenant-api、threshold-exporter、victorialogs 少了某些值就不肯 render。原本這些值有三份：lint 用 `--set`、`tests/helm` 用另一份 values 檔，還有好幾支 lint 和測試各自寫一份，結果 lint 跟測試 render 出的 tenant-api 不是同一種形狀。現在 `check_iac_helm.RENDER_BASE_VALUES` 是唯一來源，每個 chart 一個 values 檔，當作第一個 `-f` 套用，所以變體與測試自己的 `-f`／`--set` 仍可覆寫。lint 透過 `render_args()` 取用，測試透過 `_render_baseline.baseline_args()`／`render_base_file()` 取用。tenant-api 的基準改成 direct 模式，PR 模式移到 `RENDER_EXTRA_SHAPES`，兩種形狀都會 lint 與掃描。各 lint 的判定與改動前相同，只有 `check_iac_helm` 那筆豁免 finding 標的形狀名稱換成 PR 模式。`render_variants()` 與 `check_git_only_first_party_pins` 的 values 路徑現在也把 `values-*.yml` 當變體。`tests/shared/test_render_base_single_source.py` 會擋下四種副本：寫出基準檔路徑、用 `--set` 逐值抄一份基準、不經 `render_args` 自己 render chart 的 lint，以及舊的副本名稱再出現。
