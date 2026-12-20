---
section: Changed
topic: ci
issues: [5052]
created: 2026-12-20T09:00:00+00:00
---
- **工具二進位的版號與 checksum 改成一個工具一個 `toolchain/<tool>.env`（ci；[#5052](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5052)）**：hadolint、kube-linter、pint、actionlint、kustomize、yq、trufflehog、OPA 的版號、release asset 的 sha256 與下載網址只寫在該檔；既有的 BYO Prometheus 下限與 kind node image 兩個 pin 檔也搬進同一個目錄。CI 一律經 `.github/actions/install-tool` 安裝（下載快取的 key 由 pin 檔的 hash 推導；checksum 不符一律讓 job 失敗，pint、kube-linter 的 best-effort 只放過下載、解壓或安裝失敗），lint wrapper 與 `.claude/hooks/session-start.sh` 執行時讀同一個檔。trufflehog 改為下載 release tarball 並驗 sha256，不再執行上游的 `install.sh`。Renovate 的 `Toolchain binaries` PR 升版號與 fallback 映像 digest，`make toolchain-fixup` 補上 checksum 與 actionlint hook 的 `rev:`。各工具的 parity 測試由 `tests/shared/test_toolchain_single_source.py` 一支守衛取代：`toolchain/` 以外的 tracked 檔不得出現 pin 的 sha256 或映像 digest；測試與文件以外的檔不得把 pin 的鍵名（例如 `PINT_VERSION`）設成字面值（shell、YAML、Python、Makefile 的寫法都算）；`vibe-dl-*` 下載快取的 key 須由 pin 檔推導。沒有掛在 pin 鍵名上的裸版號字串不在守衛範圍內。
