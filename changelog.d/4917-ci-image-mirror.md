---
section: Changed
topic: ci
issues: [4917]
created: 2026-12-17T00:28:20+00:00
---
- **CI 改從 GHCR 鏡像拉 Docker Hub 映像（ci；[#4917](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4917)）**：Docker Hub 拒絕 runner 拉取時，必要檢查不再整批轉紅。新的 `Image Mirror` job 把 CI 用到的 Docker Hub 映像按原 digest 複製到私有的 `ghcr.io/<owner>/ci-mirror`，清單由 `scripts/ops/ci_image_mirror.py` 從原本釘著它們的檔案推導，不另外手寫；拉這些映像的 job 在同 repo 執行時改從鏡像拉，並封鎖 Docker Hub，漏網的拉取會在該 PR 上直接失敗。fork PR 照舊直接拉 Docker Hub。連帶變更：federation-e2e 的 compose 映像與 query-exporter 映像改以 digest 釘住，`renovate_fixup.py` 會一併更新 compose 的 digest。
