# ============================================================
# make/workflow.mk — git／PR 工作流與 agent 轉接檔
# ============================================================
# 由根 Makefile 依序 include（順序的理由見那裡）。⛔ 不要在這裡加會重建
# 任何 makefile 的規則（tests/ops/test_lib_makefile.py 的 unsafe_rules）。

.PHONY: git-lock
git-lock: ## 診斷 .git lock 殘留（只列、不刪；加 ARGS="--clean" 另修壞掉的 HEAD）
	@bash scripts/ops/git_check_lock.sh $(ARGS)

.PHONY: git-preflight
git-preflight: ## Git 操作前自動降噪（關閉 VS Code Git + 列出 stale lock、修 HEAD）
	@python3 scripts/ops/vscode_git_toggle.py off 2>/dev/null || true
	@bash scripts/ops/git_check_lock.sh --clean 2>/dev/null || true

.PHONY: pr-preflight
pr-preflight: ## PR 收尾前檢查
	@# quick 路徑與適用邊界見 dev-rules.md §12「快速路徑」段。
	@python3 scripts/tools/dx/pr_preflight.py $(ARGS)

.PHONY: pr-preflight-quick
pr-preflight-quick: ## PR 快速檢查（--skip-hooks 只跳 pre-commit --all-files；守衛 wiring 照跑，marker 等價）
	@python3 scripts/tools/dx/pr_preflight.py --skip-hooks $(ARGS)

.PHONY: workflow-timeouts
workflow-timeouts: ## 每個 CI job 的 timeout-minutes 對照 Actions 最近成功 run 的 p95／max 與公式值（#4999；只報告不寫檔；ARGS="--limit 50 / --workflow ci.yml / --strict"；需 gh 與網路）
	@python3 scripts/tools/dx/workflow_timeouts.py $(ARGS)

.PHONY: diag-pr
diag-pr: ## PR CI 自動排障（#446；ARGS="<PR-N>" 或 ARGS="<PR-N> --json"）
	@python3 scripts/tools/dx/diag_pr_ci.py $(ARGS)

.PHONY: squash-merge
squash-merge: ## 合併 PR 的唯一路徑：組 squash 訊息、用 commit 規則引擎驗過、釘 head sha 合併（PR=<N>；MERGE=1 才真的合，預設只印）
	@test -n "$(PR)" || { echo "usage: make squash-merge PR=<N> [MERGE=1]" >&2; exit 2; }
	@python3 scripts/tools/dx/squash_merge.py $(PR) $(if $(filter 1,$(MERGE)),--merge,)

.PHONY: session-cleanup
session-cleanup: ## Session 結束或異常終止後的清理
	@python3 scripts/ops/vscode_git_toggle.py on 2>/dev/null || true
	@bash scripts/ops/git_check_lock.sh --clean 2>/dev/null || true
	@-pkill -f "[k]ubectl.*port-forward" 2>/dev/null; true
	@rm -f _out.txt _err.txt 2>/dev/null || true
	@echo "✅ Session cleanup 完成"


.PHONY: agent-adapters
agent-adapters: ## 由 .agents/ 中性 SSOT 重生跨 AI 轉接檔（.claude/** + .cursor/skills/vibe-paths-* + .github/instructions/vibe-paths-* + AGENTS.md；改完 SSOT 必跑）
	@python3 scripts/tools/dx/gen_agent_adapters.py --generate

.PHONY: exporter-capture-jars
exporter-capture-jars: ## 依 registry 的 `jars:` 更新 repo 內的 jar（scripts/ops/exporter_capture/<pack>/jars/<sha256>.jar；改了 `jars:` 後跑，再 commit 該目錄；PACK= 限定 pack；#4508）
	@bash scripts/ops/fetch_exporter_capture_jars.sh $(PACK)

.PHONY: workflow-path-filters
workflow-path-filters: ## 重生各 workflow `on.pull_request.paths` 的 GENERATED path-trace 區塊（來源：.github/path-traces/ 的 atime 讀檔量測＋其中 .py 的字面 import；#3756）
	@python3 scripts/ops/workflow_path_filter.py generate

.PHONY: workflow-path-filters-check
workflow-path-filters-check: ## 檢查 path-trace 區塊沒有 drift，且所有 workflow 的 path filter 沒有死條目／認不得的 pattern（pre-commit 的 workflow-path-filter-check 同一支）
	@python3 scripts/ops/workflow_path_filter.py generate --check

.PHONY: converge-status
converge-status: ## 多輪修正鏈的收斂判定（協議見 vibe-converge skill；用：make converge-status SCOPE=dev/1443）
	@if [ -z "$(SCOPE)" ]; then echo "❌ SCOPE is required. e.g. make converge-status SCOPE=dev/1443"; exit 1; fi
	@python3 scripts/tools/dx/converge_status.py --scope "$(SCOPE)"
