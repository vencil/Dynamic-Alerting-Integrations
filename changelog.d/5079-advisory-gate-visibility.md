---
section: Fixed
topic: dx
issues: [5079]
created: 2026-12-22T17:00:00+00:00
---
- **`make pre-tag` 的 draft advisory 檢查，不再把「看不到」當成「沒有」（dx；[#5079](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5079)）**：登入的認證沒有權限讀未發布的 advisory 時，GitHub 回 200、只是不列 draft，`draft-advisory-check` 因此印 ✅ 放行；`advisory-patched-check` 也只驗到已發布的那些。兩個檢查改由同一支 `check_advisory_patched_versions.py` 查詢，先從回應確認看得到未發布的 advisory，否則 exit 2。查詢固定打本 repo，不再隨 `GH_REPO`、`gh repo set-default` 或 git remote 改變。**行為變更**：`ADVISORY_ACK=1` 只接受列出來的 draft，不再略過「沒有 gh」「查詢失敗」；發版用的 fine-grained PAT 要加 `Repository security advisories: Read`。
