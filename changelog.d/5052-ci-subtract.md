---
section: Changed
topic: ci
issues: [5052]
created: 2026-12-20T08:16:22+00:00
---
- **CI 減法：刪掉沒在用的流程、合併重複的檢查（[#5052](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5052)）**：
  - 刪除 `bench-aa-noise-experiment`、`bench-xmachine-aa-experiment`、`bench-probe-write-latency` 三支 workflow，以及只有它們在用的探針 benchmark 與 `scripts/tools/dx/analyze_probe.py`；稽核報告記下最後仍包含它們的 commit，供重現。
  - PR 上的手動 bench 改成 `gh workflow run bench-on-demand.yaml -f pr_number=<N>`，不再用 `/bench` 留言觸發；`bench-gate-pr` 草稿 PR 不跑，轉為 ready 時補跑。
  - 必要檢查 `Lint Documentation` 的內容併進 `Lint`，每項文件檢查在 CI 只跑一次；`Lint Documentation` 已從必要檢查與 workflow 移除。
  - `planning-status-sync` 與 PR 標題的 TRK 檢查併進 `commitlint` job，仍只發 warning 註記、不擋 merge；`check_trk_index_coverage.py` 在 GitHub Actions 下把每個發現印成 warning 註記。
  - `playwright`、`security-audit` 不再在推 main 時跑；`grafana-plugin-smoke` 先用 `grafana_plugin_smoke.py --may-need-run-since` 判斷 PR 有沒有可能相關的檔，沒有就不裝 Go。
