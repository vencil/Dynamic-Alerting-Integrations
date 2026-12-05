---
section: Added
topic: ci
issues: [4483]
created: 2026-12-04T10:00:00+00:00
---
- **只從 repo 安裝的 chart 只能釘已發布的第一方映像（lint；[#4483](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4483)）**：新 pre-commit hook `git-only-first-party-pins`（`check_git_only_first_party_pins.py`）讀 `check_chart_pull_surface.GIT_ONLY` 每個 chart 的 `values*.yaml`，並以預設值與各 values 變體 `helm template`，每個 `ghcr.io/vencil/*` 映像的 tag 都要是它那條發布線已存在的 git tag（本地沒有就查 origin）；沒有對應發布線的第一方映像也擋。以 digest 釘的不查。先前 `helm/vector` 釘了尚未發布的 `tenant-api:v2.9.25`，`check_image_refs_resolve.py` 略過第一方映像、release job 只查它發布的 chart，沒有任何閘門看得到。
