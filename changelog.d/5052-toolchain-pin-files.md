---
section: Changed
topic: ci
issues: [5052, 5085]
created: 2026-12-20T09:00:00+00:00
---
- **工具二進位的版號與 checksum 改成一個工具一個 `toolchain/<tool>.env`（ci；[#5052](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5052)）**：hadolint、kube-linter、pint、actionlint、kustomize、yq、trufflehog、OPA、golangci-lint、trivy、crane、kind、Vector、promtool、helm 的版號、sha256 與下載網址只寫在該檔（VictoriaMetrics 同在該目錄）（promtool 版號仍須等於部署的 Prometheus、Vector 等於部署的映像）；BYO Prometheus 下限與 kind node image 也搬進同一目錄。CI、dev container（`.devcontainer/install-tools.sh`，取代三支 `install-*.sh`）、recipe-preview 映像、Makefile 與 `.claude/hooks/session-start.sh` 都讀同一個檔；`install_tool.sh` 裝完執行 binary 核對版號，不符 rc 3。Renovate 的 `Toolchain binaries` PR 升版號（major 須 Dashboard 打勾），`make toolchain-fixup` 補 checksum 與副本。各工具的 parity 測試由 `tests/shared/test_toolchain_single_source.py` 取代：`toolchain/` 以外不得出現 pin 的 sha256 或 digest、不得把 pin 鍵名設成字面值、action 的 `with:` 與 devcontainer feature 選項不得重寫 pin 的版號、下載快取 key 須由 pin 檔推導。
