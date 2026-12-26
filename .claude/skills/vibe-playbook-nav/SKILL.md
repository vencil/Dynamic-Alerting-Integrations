---
name: vibe-playbook-nav
description: Route Vibe 任務到對應 Playbook 章節，避免通讀全文。Use when starting work touching K8s, docker exec, release/tagging, conf.d, benchmark, Playwright E2E, Go race flake, port-forward, Helm, Windows git 逃生門, or unsure which section applies. SKIP if no playbook topic is involved.
---
<!-- 此檔為產生物，來源 .agents/skills/vibe-playbook-nav/SKILL.md —— 請改那份 SSOT，再跑 `make agent-adapters`；不要直接編輯這份複本。 -->

# vibe-playbook-nav — 任務分流 + Playbook 索引

Vibe 專案的 Playbook（`docs/internal/*-playbook.md`）篇幅很長。不讀對章節直接動手是踩坑主因。本 skill 把任務類型對映到**具體章節**，30 秒找到上下文。

## 任務分流表

| 任務類型 | 必讀 | 選讀 | 跳過條件 |
|---------|------|------|---------|
| 跑 pytest / 新增測試 | [test-map](../../../docs/internal/test-map.md) §測試基礎設施 + §Test Markers | [testing-playbook](../../../docs/internal/testing-playbook.md) §迴歸測試與守衛 | 已熟悉 marker/fixture 慣例且非首次 |
| 修 Go test race / flake | testing-playbook §Go 並發測試 flake | — | — |
| 跑 benchmark / 效能分析 | [benchmark-playbook](../../../docs/internal/benchmark-playbook.md) 全文 | testing-playbook §負載注入 | — |
| docker exec / K8s 操作 | [windows-mcp-playbook](../../../docs/internal/windows-mcp-playbook.md) §核心原則 + §已知陷阱 | — | 只跑 Python，不碰 docker 與 K8s |
| Release / 推 tag | [github-release-playbook](../../../docs/internal/github-release-playbook.md) 全文 | — | — |
| 新增 Python 工具 | testing-playbook §SAST 合規 + test-map | — | 純修改現有工具（非新增） |
| 修改 conf.d/ 相關邏輯 | testing-playbook §conf.d/ YAML 格式陷阱 | — | — |
| **純文件修改** | **不需讀 Playbook** | — | ✅ pre-commit hooks 自動把關 |
| **純程式碼邏輯修改** | **不需讀 Playbook** | — | ✅ 不涉及 K8s/docker/release/conf.d |
| 負載測試 / Alert 驗證 | testing-playbook §負載注入 + §HA 相關測試 | benchmark-playbook §Under-Load | — |
| Playwright E2E | testing-playbook §Playwright E2E 測試 | — | — |
| 寫 PromQL 規則 / promtool 測試 | testing-playbook §PromQL rule-test traps | — | — |
| 測試或 CI 卡住 / worktree 裡才紅 | testing-playbook §卡住時怎麼查 + §Dev Container 與 worktree | — | — |
| 版號管理 / bump | github-release-playbook §Step 1 + §Step 3 | — | — |
| FUSE 卡死需 Windows 逃生門 | windows-mcp-playbook §修復層 C + §Git 操作決策樹 | — | FUSE 正常運作時不需讀 |
| **git commit / push** | **不需讀 Playbook** | — | ✅ FUSE 正常時直接操作；卡住才查逃生門 |
| **PR merge 前收尾** | **不需讀 Playbook** | — | ✅ `make pr-preflight` 自動檢查 |

## Playbook 索引

| Playbook / Map | 涵蓋領域 |
|----------------|---------|
| [`testing-playbook.md`](../../../docs/internal/testing-playbook.md) | 測試排錯：K8s、負載注入、PromQL 規則測試、Go flake、Playwright、守衛與 mutation、Forge E2E |
| [`benchmark-playbook.md`](../../../docs/internal/benchmark-playbook.md) | Benchmark 方法論、執行環境、踩坑記錄 |
| [`test-map.md`](../../../docs/internal/test-map.md) | 測試架構：注入 seam、helper、markers、snapshot、怎麼只跑一部分 |
| [`windows-mcp-playbook.md`](../../../docs/internal/windows-mcp-playbook.md) | Docker exec、Shell 陷阱、Port-forward、Helm 防衝突、FUSE Phantom Lock、Windows 逃生門 |
| [`github-release-playbook.md`](../../../docs/internal/github-release-playbook.md) | 發版：收尾 PR、pre-tag、推 tag、GitHub Release、release gate 失敗排查、try-local 升版 |

## Playbook 維護原則

Playbook 是 **living documents**，跟隨專案演進持續更新：

1. **踩到新坑就回寫**：寫進對應主題的那一節，格式是症狀／原因／做法；不要依版本另開「Lessons Learned」
2. **擋住了就刪**：坑已經由 hook 或測試擋住、讀者不必先知道時，把那一條刪掉。`make playbook-freshness-ll` 列出落後目前版本的 Playbook；pre-tag 會跑它，但**只提醒、不擋**
3. **交叉引用**：Playbook 之間用相對連結互相引用，避免重複內容。環境層陷阱統一在 windows-mcp-playbook 維護
4. **全局 vs 領域**：CLAUDE.md 只放指引級摘要（指向哪個 Playbook），詳細步驟和陷阱清單放 Playbook 內
5. **驗證更新**：Playbook 內的數字（Rule Pack 數量、工具數量等）在版本升級時一併更新

## 使用法

1. 讀完任務分流表，找到當前任務對應列
2. 讀「必讀」欄位**逐字列出**的範圍——標「§章節」就只讀那幾節，標「全文」就讀整份
3. 讀完再動手；不符「跳過條件」就不要略過
4. 遇到新陷阱 → 更新對應 Playbook + 更新此 skill 的分流表
