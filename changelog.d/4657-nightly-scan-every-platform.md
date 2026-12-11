---
section: Security
topic: ci
issues: [4657]
created: 2026-12-11T15:30:00+00:00
---
- **nightly 掃描的第三方與交付映像涵蓋 arm64（ci；[#4657](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4657)）**：`nightly-image-scan` 的 scan-thirdparty 與 scan-delivered 先前把 multi-arch ref 交給 trivy-action，Trivy 只掃 runner 的平台（amd64），arm64 不在任何掃描裡。現在改由新的 `scan_image_platforms.py` 執行，它用的是 release 掃描同一套程式（#3898）：從 registry 讀出 index，對我們發布的每個平台（`release_publish.PLATFORMS`：linux/amd64、linux/arm64）各用自己的 digest 掃一次，每份報告都要寫著那個 digest 與 os/arch，否則該映像判為掃描失敗。某個平台缺少或重複出現時同樣判為失敗。發現弱點不會讓步驟失敗，照舊只回報。`summarize_trivy_cve.sh` 多了目錄模式，合併各平台的報告：同一個 CVE 只算一次，表格多一欄標出在哪些平台出現；各平台嚴重度不同時取最高。讀 Docker Hub 的 index 時改用既有的 `DOCKERHUB_USERNAME`／`DOCKERHUB_TOKEN` 帳號直接取 token（`_lib_registry.Repository` 新增 `credentials_first`，並允許 Docker Hub 的 token 服務 `auth.docker.io`），不再先以匿名身分讀，避免共用 runner 的匿名限流。豁免清冊改由工具依 bucket 選取：第三方讀 `.github/trivy-waivers/<name>/`，交付桶一律不讀；摘要直接讀掃描實際用的那一份，不再由 workflow 傳一個必須相同的表示式。`release_publish.PLATFORMS` 與 release.yaml 每個 build 的 `platforms:`、`verify_multiarch.sh` 要求的架構三者必須一致，由測試守住。
