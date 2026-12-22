---
section: Changed
topic: dx
issues: [5079]
created: 2026-12-21T16:05:58+00:00
---
- **Cowork VM 不再作為工作環境，發版改在 Dev Container 用 `gh`（dx；[#5079](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5079)）**：Dev Container 加裝 GitHub CLI（github-cli feature，釘版），發版手冊改寫成現行路徑：git、推 tag、`make pre-tag` 與 GitHub API 都在 Dev Container 的同一個 shell 做，Release 用 `gh release create --notes-file` 建立（一律帶 `-R` 指定 repo，`create` 另帶 `--verify-tag`），不再經 Windows MCP 的 PowerShell REST；PR CI 排查改指向 `diag_pr_ci.py`。`diag_pr_ci.py` exit 3 的提示改成「從 Dev Container 或連得到 api.github.com 的主機重跑」，exit code 不變。`sed -i` 攔截不再比對 Cowork 沙箱的 `/sessions/*/mnt/` 路徑。
