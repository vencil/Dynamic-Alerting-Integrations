# ============================================================
# Makefile — Dynamic Alerting Integrations
# ============================================================
SHELL := /bin/bash
# ⛔ pipefail（#5021 B3）：沒有它，recipe 裡 `a | tail -3` 的結束碼是 tail 的，
# a 失敗也回 0（contract-test 的 pip install 就這樣吞錯）。代價是「下游提早
# 結束」的管線會因上游收到 SIGPIPE 而轉紅：`x | grep -q`、`x | awk '{...; exit}'`、
# `x | head` 不要寫在 recipe 裡——改成先把輸出收進變數再比對（`case`），
# 或讓下游讀完全部輸入。⚠️ 只管 make 自己起的 shell：`bash -c '…'`、dx-run
# 等內層 shell 不繼承，要在裡面自己 `set -o pipefail`。
.SHELLFLAGS := -o pipefail -c
.DEFAULT_GOAL := help

# ── pytest-xdist worker 數（make test / coverage 共用）──
# ⚠️ 這個數字是效能參數，不是正確性參數。本 repo 的測試大量 spawn 子程序
# （sys.executable、git）並各自帶 timeout=10~300；子程序被環境拖慢到超過
# 那個 timeout 就是 subprocess.TimeoutExpired——Windows host 與 Linux 容器
# 都量到過、6 與 16 個 worker 都出現過，改 worker 數消不掉它（根治是少
# spawn + 共用 runner，見 test-map.md §平行 vs 循序）。
# 預設 auto、不分平台：曾經給 Windows host 設 6，依據只有「6 與 16 wall
# 相同」——那證明 6 沒有損失，沒證明 auto 有損失，而一個 OS 分支會讓讀者
# 以為 Windows 有問題。這套測試 spawn-bound，多開 worker 收益有限；想調就
# 自己量：make test PYTEST_WORKERS=6。
PYTEST_WORKERS ?= auto

# 所有 recipe 的 Python 一律跑在 UTF-8 mode（PEP 540；與逐行 `-X utf8` 等價，
# 實測 `PYTHONUTF8=1 python foo.py` 與 `python -X utf8 foo.py` 行為相同）。
#
# 為什麼需要：CPython 到 3.14 為止，`subprocess(..., text=True)` 沒帶 `encoding=`
# 時用 **locale codec** 解碼子行程輸出。在 zh-TW Windows host（cp950）上，讀本
# repo 自己的中文 commit subject 就會炸 `UnicodeDecodeError: 'cp950' codec can't
# decode byte 0x8f`——而且例外是在 subprocess 的 reader thread 裡拋的，呼叫端只
# 拿到 `stdout=None`，接著在下一行炸一個看似無關的 `AttributeError`。
# pre-commit 的 python entry 全都帶 `-X utf8`，所以 hook 路徑一直免疫；本檔的 83
# 處 Python 呼叫則一個都沒有，`make <target>` 才是真正的曝險面。
#
# ⛔ 這是**入口止血、不是修法**：真正的修法是讓每個 subprocess 呼叫自己 pin
# `encoding=`（#1374 追蹤，136 站）。UTF-8 mode 會讓那類缺陷在本機**看不出來**，
# 所以別因為這行存在就認為 #1374 可以關掉。
# ⚠️ export 不會跨過 `docker exec`；容器內的呼叫不吃這行，但容器 locale 本來就是
# UTF-8，沒有曝險。`make dc-*` 因此不需要額外處理。
# ⚠️ 用 export 而非逐行 `-X utf8`，是因為逐行版蓋不到 `bash xxx.sh` 間接叫起的
# Python（實測 export 會傳進巢狀 bash），而且下一個新增的呼叫一定會被漏掉。
export PYTHONUTF8=1

CLUSTER  := dynamic-alerting-cluster
TENANT   ?= db-a
COMP     ?= threshold-exporter
ENV      ?= local
OCI_REGISTRY ?= ghcr.io/vencil

# ----------------------------------------------------------
# 部署與環境
# ----------------------------------------------------------
.PHONY: setup
setup: ## 部署全部資源 (Kind cluster + DB + Monitoring)
	@./scripts/setup.sh

.PHONY: reset
reset: ## 清除後重新部署
	@./scripts/setup.sh --reset

.PHONY: clean
clean: ## 清除所有 K8s 資源（保留 cluster）
	@./scripts/cleanup.sh

.PHONY: destroy
destroy: clean ## 清除資源 + 刪除 Kind cluster
	@kind delete cluster --name $(CLUSTER)

# ----------------------------------------------------------
# 驗證 & 測試
# ----------------------------------------------------------
.PHONY: verify
verify: ## 驗證 Prometheus 指標抓取
	@./scripts/verify.sh

.PHONY: benchmark
benchmark: ## 效能基準測試 (使用: make benchmark ARGS="--routing-bench --alertmanager-bench --reload-bench --json")
	@# --under-load splits conf.d with da-guard (#4570): .build/da-guard unless
	@# DA_GUARD_BINARY is set; not built here, the other modes need none.
	@$(DA_GUARD_ENV) bash scripts/benchmark.sh $(ARGS)

.PHONY: go-bench
go-bench: ## Go micro-benchmark (-count=5, 含 1000T incremental reload，需 ~3min)
	cd components/threshold-exporter/app && go test -bench=. -benchmem -count=5 -run="^$$" -timeout=15m ./...

.PHONY: go-bench-clean
go-bench-clean: ## Go micro-benchmark via bench_wrapper (stdout-clean, -json filtered; Planning A-15)
	@cd components/threshold-exporter/app && \
		BENCH_OUT_DIR="$${BENCH_OUT_DIR:-$${PWD}/_out}" \
		bash $(CURDIR)/scripts/tools/ops/bench_wrapper.sh \
		-bench=. -benchmem -count=$${COUNT:-5} -run="^$$" -timeout=15m ./...

.PHONY: bench-interleave
bench-interleave: ## bench_interleave.sh 本機 smoke（base==pr、ROUNDS=2、短 benchtime）— 驗 interleave+canary+benchstat 機制，不需 GH Actions
	@mkdir -p .build/bench-interleave
	@command -v benchstat >/dev/null 2>&1 || { echo "[bench-interleave] benchstat 未安裝 → go install golang.org/x/perf/cmd/benchstat@latest"; exit 2; }
	@BASE_DIR="$(CURDIR)/components/threshold-exporter/app" \
		PR_DIR="$(CURDIR)/components/threshold-exporter/app" \
		CANARY_DIR="$(CURDIR)/scripts/tools/ops/bench-canary" \
		BENCH_OUT_DIR="$(CURDIR)/.build/bench-interleave" \
		ROUNDS="$${ROUNDS:-2}" BENCHTIME="$${BENCHTIME:-1s}" CANARY_BENCHTIME="$${CANARY_BENCHTIME:-1s}" \
		BENCH_RE="$${BENCH_RE:-_1000(_|$$)|Simulate_DeepChain}" \
		bash $(CURDIR)/scripts/tools/ops/bench_interleave.sh
	@echo "[bench-interleave] benchstat base vs pr（base==pr → 應 ~無差；canary 兩條應出現）:"
	@benchstat -filter '.unit:(sec/op OR B/op OR allocs/op)' \
		.build/bench-interleave/bench-base.txt .build/bench-interleave/bench-pr.txt || true

.PHONY: benchmark-report
benchmark-report: ## 1000-scale baseline (20 benches: 8 flat + 5 hierarchical + 4 mixed-mode + 1 churn + 2 pkg/config library) → .build/bench-baseline.txt（release-baseline source for release-attach-bench-baseline.yaml；起於 #60 Phase 1 informational pilot，Phase 2 gate 已轉 #435/#458；COUNT/BENCHTIME 可覆寫）
	@mkdir -p .build
	@echo "[benchmark-report] running 1000-scale baseline (count=$${COUNT:-6}, benchtime=$${BENCHTIME:-3s}; samples 2..N treated as steady-state by Phase 2 median-of-5)"
	@cd components/threshold-exporter/app && \
		BENCH_OUT_DIR="$(CURDIR)/.build" \
		bash $(CURDIR)/scripts/tools/ops/bench_wrapper.sh \
		-bench='_1000(_|$$)|MixedMode|Simulate_DeepChain' -benchmem -count=$${COUNT:-6} -run='^$$' \
		-timeout=20m -benchtime=$${BENCHTIME:-3s} ./...
	@cp .build/bench.out.txt .build/bench-baseline.txt
	@echo "[benchmark-report] wrote .build/bench-baseline.txt ($$(wc -l < .build/bench-baseline.txt) lines)"
	@echo "[benchmark-report] Phase 1 informational — review trend manually before tagging (issue #60)"

.PHONY: benchmark-report-warn
benchmark-report-warn: ## benchmark-report 但失敗不阻擋（pre-tag 用，issue #60 Phase 1 informational）
	@$(MAKE) benchmark-report || \
		echo "[pre-tag] ⚠ benchmark-report failed (informational, not blocking — issue #60 Phase 1)"

.PHONY: soak-readiness
soak-readiness: ## v2.8.0 readiness chaos soak (4hr default; ARGS="--duration-min 240 --reload-interval-sec 60 --metrics-poll-sec 30"). 需先啟動 threshold-exporter 並指向 conf.d；需要 da-guard：DA_GUARD_BINARY，未設就建 .build/da-guard
	@mkdir -p .build/v2.8.0-soak
	@echo "[soak-readiness] 預設跑 240 分鐘 / 60s reload interval / 30s metric poll"
	@echo "[soak-readiness] 確認 threshold-exporter 已在 TARGET_URL（預設 http://localhost:8080）跑起來"
	@$(DA_GUARD_ENV) python3 scripts/tools/dx/run_chaos_soak.py \
		--target-url $${TARGET_URL:-http://localhost:8080} \
		--config-dir $${CONFIG_DIR:-components/threshold-exporter/config/conf.d} \
		--output-dir .build/v2.8.0-soak \
		$${ARGS:---duration-min 240 --reload-interval-sec 60 --metrics-poll-sec 30}
	@python3 scripts/tools/dx/render_soak_diff.py \
		--input-dir .build/v2.8.0-soak \
		--output .build/v2.8.0-soak/soak-report.md
	@echo "[soak-readiness] report: .build/v2.8.0-soak/soak-report.md"

.PHONY: soak-readiness-smoke
soak-readiness-smoke: ## soak-readiness 短版（2 分鐘）— 驗證 harness 本身正常，不替代真實 soak
	@$(MAKE) soak-readiness ARGS="--duration-min 2 --reload-interval-sec 10 --metrics-poll-sec 5"

.PHONY: bench-history-analyze
bench-history-analyze: ## 拉最近 N 次 bench-record artifact + 算 per-bench 統計 + GO/NO-GO 決議（issue #67 Phase 2 readiness 工具；ARGS=--limit 28 / --ci / --no-gate / --cache-dir DIR）
	@python3 ./scripts/tools/dx/analyze_bench_history.py $(ARGS)

.PHONY: bench-e2e
bench-e2e: ## B-1 Phase 2 e2e harness — local-only (5-8 min wall-clock). COUNT=N runs (default 30), E2E_FIXTURE_KIND=synthetic-v1|synthetic-v2|customer-anon (default synthetic-v2). The synthetic fixture generator needs da-guard (DA_GUARD_BINARY; unset builds .build/da-guard).
	@$(DA_GUARD_ENV) bash ./scripts/ops/bench_e2e_run.sh

.PHONY: bench-e2e-aggregate
bench-e2e-aggregate: ## Aggregate existing per-run-*.json under tests/e2e-bench/bench-results/ without re-running the stack. ARGS=--baseline-glob '...' --gate-threshold-pct 30
	@cd tests/e2e-bench && python3 aggregate.py $(ARGS)

.PHONY: perf-datools-baseline
perf-datools-baseline: ## da-tools 容量基線（預設 2500 租戶）：batch-diagnose／threshold-recommend／offboard／drift-detect／config-history snapshot 對 stub Prometheus 與假 kubectl 的 HTTP 請求數、子行程數、開檔數（決定性）＋牆鐘時間（參考）。ARGS=--tenants N --json FILE；需要 da-guard（DA_GUARD_BINARY，未設就建 .build/da-guard）。不在預設測試裡。
	@$(DA_GUARD_ENV) python3 tests/perf/datools_capacity_baseline.py $(ARGS)

.PHONY: federation-e2e
federation-e2e: ## ADR-020 (#516) federation request-path E2E — docker-compose gateway/proxy/storage, renders the real chart config, runs the pytest scenarios. NOT part of `make test`.
	@bash ./scripts/ops/federation_e2e_run.sh

.PHONY: test-alert
test-alert: ## 硬體故障/服務中斷測試 — Kill process 模擬 Hard Outage (使用: make test-alert TENANT=db-b)
	@./scripts/test-alert.sh $(TENANT)

.PHONY: demo-showcase
demo-showcase: ## 5-Tenant 產品展演 — 展示 Rule Pack、四層路由、三態、domain policy、blast radius
	@bash ./scripts/demo-showcase.sh

# ----------------------------------------------------------
# Component 管理
# ----------------------------------------------------------
.PHONY: component-build
component-build: ## Build component image (使用: make component-build COMP=threshold-exporter)
	@echo "Building $(COMP)..."
	@# threshold-exporter builds from the repo root: its builder runs
	@# scripts/ops/go_build.sh (#3425; Dockerfile.dockerignore narrows the context,
	@# which only BuildKit reads — hence buildx, as docker-build-all).
	@if [ "$(COMP)" = "threshold-exporter" ]; then \
		docker buildx build --load -t $(COMP):dev -f components/$(COMP)/app/Dockerfile .; \
	elif [ -d "components/$(COMP)/app" ]; then \
		cd components/$(COMP)/app && docker build -t $(COMP):dev .; \
	else \
		echo "Error: components/$(COMP)/app not found"; exit 1; \
	fi
	kind load docker-image $(COMP):dev --name $(CLUSTER)
	@echo "✓ $(COMP):dev loaded"

.PHONY: component-deploy
component-deploy: ## Deploy threshold-exporter 到 kind（使用: make component-deploy COMP=threshold-exporter ENV=local）：組裝 CONFDIR（預設 dev 範例樹）成 ADR-042 切片、server-side apply，再 helm upgrade 帶 environments/$(ENV) 與切片的 values.yaml
	@# ADR-042: the chart renders no ConfigMap; it mounts the assembler's
	@# shards. Same three steps as a customer's deploy (gitops-deployment.md
	@# section 3): assemble, apply the shards, install with their values.
	@if [ "$(COMP)" != "threshold-exporter" ]; then \
		echo "ERROR: component-deploy deploys COMP=threshold-exporter only (the one component with a chart and an environments/ overlay)"; exit 2; \
	fi
	@ALLOW_SAMPLE_CONFDIR=1 bash scripts/ops/configmap_assemble.sh "$$CONFDIR" "$$CONFIGMAP_OUTDIR"
	@kubectl create namespace monitoring --dry-run=client -o yaml | kubectl apply -f -
	@kubectl apply --server-side -n monitoring -f "$$CONFIGMAP_OUTDIR/configmaps.yaml"
	@helm upgrade --install threshold-exporter helm/threshold-exporter \
		-n monitoring \
		-f environments/$(ENV)/threshold-exporter.yaml \
		-f "$$CONFIGMAP_OUTDIR/values.yaml"
	@# 逾時就是沒部署成功：非零退出，不印 ✓（#5021 B6；以前印 "Wait timed out" 後照樣 rc 0）。
	@kubectl wait --for=condition=ready pod -l app=threshold-exporter -n monitoring --timeout=60s || { \
		echo "ERROR: threshold-exporter pod not ready within 60s (kubectl get pods -n monitoring -l app=threshold-exporter; kubectl logs -n monitoring -l app=threshold-exporter)" >&2; \
		exit 1; }
	@echo "✓ threshold-exporter deployed"

.PHONY: component-logs
component-logs: ## View component logs
	@kubectl logs -n monitoring -l app=$(COMP) -f

# ----------------------------------------------------------
# 快捷操作
# ----------------------------------------------------------
.PHONY: status
status: ## 顯示所有 Pod 狀態
	@kubectl get pods,svc -A | grep -v "kube-system" | grep -v "local-path-storage"

.PHONY: logs
logs: ## 查看 DB 日誌 (使用: make logs TENANT=db-b)
	@kubectl logs -n $(TENANT) -l app=mariadb -c mariadb --tail=50 -f

.PHONY: shell
shell: ## 進入 DB CLI (使用: make shell TENANT=db-a)
	@kubectl exec -it -n $(TENANT) deploy/mariadb -c mariadb -- mariadb --defaults-file=/etc/mysql/credentials/.my.cnf

.PHONY: inspect-tenant
inspect-tenant: ## AI Agent: 檢查 Tenant 健康 (使用: make inspect-tenant TENANT=db-a)
	@python3 ./scripts/tools/ops/diagnose.py $(TENANT)

.PHONY: git-lock
git-lock: ## 診斷 .git lock 殘留（只列、不刪；加 ARGS="--clean" 另修壞掉的 HEAD）
	@bash scripts/session-guards/git_check_lock.sh $(ARGS)

.PHONY: git-preflight
git-preflight: ## Git 操作前自動降噪（關閉 VS Code Git + 列出 stale lock、修 HEAD）
	@python3 scripts/session-guards/vscode_git_toggle.py off 2>/dev/null || true
	@bash scripts/session-guards/git_check_lock.sh --clean 2>/dev/null || true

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

.PHONY: vscode-git-off
vscode-git-off: ## 關閉 VS Code Git（Agent session 用）
	@python3 scripts/session-guards/vscode_git_toggle.py off

.PHONY: vscode-git-on
vscode-git-on: ## 開啟 VS Code Git（手動開發用）
	@python3 scripts/session-guards/vscode_git_toggle.py on

.PHONY: session-cleanup
session-cleanup: ## Session 結束或異常終止後的清理
	@python3 scripts/session-guards/vscode_git_toggle.py on 2>/dev/null || true
	@bash scripts/session-guards/git_check_lock.sh --clean 2>/dev/null || true
	@-pkill -f "[k]ubectl.*port-forward" 2>/dev/null; true
	@rm -f _out.txt _err.txt 2>/dev/null || true
	@python3 scripts/tools/lint/validate_planning_session_row.py 2>/dev/null || true
	@echo "✅ Session cleanup 完成"

.PHONY: check-planning-bloat
check-planning-bloat: ## 偵測 §12.1 Session Ledger 膨脹 row（dev-rules §A6；用：ARGS="--limit 1500" 覆寫）
	@python3 scripts/tools/lint/validate_planning_session_row.py $(ARGS)

.PHONY: agent-progress
agent-progress: ## 長時 agent progress ledger 快照 + liveness 探針（協議見 vibe-subagent-review skill；用：make agent-progress SCOPE=dev/sec741 [N=10]）
	@if [ -z "$(SCOPE)" ]; then echo "❌ SCOPE is required. e.g. make agent-progress SCOPE=dev/sec741"; exit 1; fi
	@n='$(N)'; case "$$n" in ""|*[!0-9]*) [ -n "$$n" ] && echo "⚠️  N='$$n' 非數字，改用預設 10"; n=10;; esac; \
	files=$$(find "$(SCOPE)" -name 'PROGRESS.jsonl' 2>/dev/null | sort); \
	if [ -z "$$files" ]; then echo "⚠️  $(SCOPE) 下沒有 PROGRESS.jsonl（目錄不存在、agent 尚未寫入、或 spawn prompt 未內嵌 ledger 契約）"; exit 1; fi; \
	for f in $$files; do \
		echo "== $$f =="; tail -n "$$n" "$$f"; \
		if [ -n "$$(find "$$f" -mmin +15 2>/dev/null)" ]; then echo "⚠️  LIVENESS: $$f 已 >15 分鐘未更新——agent 可能卡死/zombie，考慮介入"; fi; \
		echo ""; \
	done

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

.PHONY: win-commit
win-commit: ## Windows 逃生門：sandbox hook-gate → Windows stage/commit/push。用：make win-commit MSG=_msg.txt FILES="a b" [SKIP=hook1,hook2] [SKIP_HOOKS=1]
	@if [ -z "$(MSG)" ]; then echo "❌ MSG is required. e.g. make win-commit MSG=_msg.txt"; exit 1; fi
	@if [ ! -f "$(MSG)" ]; then echo "❌ Message file not found: $(MSG)"; exit 1; fi
	@echo "=== Windows Escape Hatch: hook-gate + commit + push ==="
	@echo "  MSG=$(MSG)  FILES=$(FILES)  SKIP=$(SKIP)  SKIP_HOOKS=$(SKIP_HOOKS)"
	@# --- [1/3] Sandbox hook gate -----------------------------------------
	@# The Windows-side COMMIT uses --no-verify internally (trap #36: pre-commit
	@# hooks hardcode Linux python path). We close that gap HERE by running
	@# pre-commit in the Cowork VM against the FILES list, which has a
	@# complete Python+pyyaml env (its files still come through the FUSE
	@# mount — see run_hooks_sandbox.sh). SKIP_HOOKS=1 bypasses for
	@# emergencies (e.g. runner crash); use sparingly.
	@# ⛔ [3/3] push is NOT in that picture any more (#1487): it dropped
	@# --no-verify, so git runs the pre-push hook on the Windows side. Two of
	@# the three guards still stand down there — the wrapper sets
	@# MKDOCS_STRICT_BYPASS=1 and GIT_PREFLIGHT_BYPASS=1 by name — so the one
	@# actually judging is the direct-push-to-main gate, the one with no flag.
	@if [ -z "$(FILES)" ]; then \
		echo "--- [1/3] Hook gate SKIPPED (FILES empty) ---"; \
	elif [ "$(SKIP_HOOKS)" = "1" ]; then \
		echo "--- [1/3] Hook gate BYPASSED (SKIP_HOOKS=1) ---"; \
	else \
		echo "--- [1/3] Sandbox hook gate ---"; \
		SKIP="$(SKIP)" bash scripts/ops/run_hooks_sandbox.sh $(FILES) || { \
			echo ""; \
			echo "❌ Sandbox hooks failed. Fix the issues above, then retry."; \
			echo "   Emergency bypass: make win-commit ... SKIP_HOOKS=1"; \
			exit 1; \
		}; \
	fi
	@echo ""
	@echo "--- [2/3] Windows stage + commit ---"
	@# Only WSL runs the batch from here (#2248). A Windows_NT branch used to
	@# call `cmd.exe /c` from Git Bash: MSYS rewrote `/c` as a path, cmd.exe
	@# started interactive, read EOF and returned 0, and the recipe printed
	@# Done with nothing committed. A Windows host has no make by default, so
	@# that branch is gone -- there the else branch prints the three commands.
	@if [ -x /mnt/c/Windows/System32/cmd.exe ]; then \
		CMD_EXE="/mnt/c/Windows/System32/cmd.exe"; \
		if [ -n "$(FILES)" ]; then \
			$$CMD_EXE /c "scripts\\ops\\win_git_escape.bat add $(FILES)" || exit 1; \
		fi; \
		SKIP="$(SKIP)" $$CMD_EXE /c "set SKIP=$(SKIP)&& scripts\\ops\\win_git_escape.bat commit-file $(MSG)" || exit 1; \
		echo ""; \
		echo "--- [3/3] Windows push ---"; \
		$$CMD_EXE /c "scripts\\ops\\win_git_escape.bat push" || exit 1; \
		echo "✅ Done (hook-gated + committed + pushed)"; \
	else \
		echo ""; \
		echo "⚠  No WSL cmd.exe here: this recipe does not run the Windows batch itself."; \
		echo "   Hooks already ran above. Copy/paste the following into Windows cmd.exe (repo root):"; \
		echo ""; \
		if [ -n "$(FILES)" ]; then \
			echo "     scripts\\ops\\win_git_escape.bat add $(FILES)"; \
		else \
			echo "     REM (skip add — assumes files already staged)"; \
		fi; \
		echo "     set SKIP=$(SKIP)"; \
		echo "     scripts\\ops\\win_git_escape.bat commit-file $(MSG)"; \
		echo "     scripts\\ops\\win_git_escape.bat push"; \
		echo ""; \
		echo "   (從 MCP 環境：用 Desktop Commander 的 cmd shell 執行上面三行。)"; \
	fi

.PHONY: commit-bypass-hh
commit-bypass-hh: ## FUSE Trap #57 窄 bypass: SKIP=head-blob-hygiene git commit (Issue #53)。用：make commit-bypass-hh ARGS="-F _msg.txt" [EXTRA_SKIP=hook1,hook2]
	@# v2.8.0 Issue #53: codified narrow bypass for FUSE Trap #57 (head-blob-hygiene
	@# hook hangs 17+ min on FUSE side). Replaces the sledgehammer `git commit
	@# --no-verify` — commit-msg hook + other pre-commit hooks still run, so
	@# header / scope / body-length validation catch errors locally instead of
	@# on CI. Use case: `make commit-bypass-hh ARGS="-F _msg.txt"`
	@#
	@# EXTRA_SKIP: additional hooks to skip (comma-separated). Do NOT add
	@# commit-msg-validator or commitlint-ish hooks here — defeats the point.
	@if [ -z "$(ARGS)" ]; then \
		echo "❌ ARGS is required. e.g. make commit-bypass-hh ARGS=\"-F _msg.txt\""; \
		echo "   Equivalent to: SKIP=head-blob-hygiene git commit <ARGS>"; \
		exit 1; \
	fi
	@skip_list="head-blob-hygiene"; \
	if [ -n "$(EXTRA_SKIP)" ]; then skip_list="$$skip_list,$(EXTRA_SKIP)"; fi; \
	echo "=== commit-bypass-hh (SKIP=$$skip_list) ==="; \
	SKIP="$$skip_list" git commit $(ARGS)

.PHONY: fuse-commit
fuse-commit: ## FUSE phantom lock 逃生門：純 sandbox plumbing commit。用：make fuse-commit MSG=_msg.txt FILES="a b" [AMEND=1]
	@if [ -z "$(MSG)" ]; then echo "❌ MSG is required. e.g. make fuse-commit MSG=_msg.txt FILES=\"a b\""; exit 1; fi
	@if [ ! -f "$(MSG)" ]; then echo "❌ Message file not found: $(MSG)"; exit 1; fi
	@if [ -z "$(FILES)" ]; then echo "❌ FILES is required. e.g. make fuse-commit MSG=_msg.txt FILES=\"a b\""; exit 1; fi
	@echo "=== FUSE plumbing commit: $(MSG) <- $(FILES) ==="
	@# Auto-mode: uses plumbing only if phantom lock detected, else normal git
	@# (hooks run in normal path; preflight gates the push either way).
	@if [ "$(AMEND)" = "1" ]; then \
		python3 scripts/ops/fuse_plumbing_commit.py --auto --amend --msg $(MSG) $(FILES); \
	else \
		python3 scripts/ops/fuse_plumbing_commit.py --auto --msg $(MSG) $(FILES); \
	fi

.PHONY: fuse-locks
fuse-locks: ## 偵測 .git/ 的 phantom lock（FUSE 鬼影）
	@python3 scripts/ops/fuse_plumbing_commit.py --show-locks

.PHONY: recover-index
recover-index: ## FUSE index corruption 逃生門：從 HEAD 重建 .git/index (只要提到 CHECK＝只診斷不修)
	@# The SIGNAL IS THAT THE OPERATOR TYPED `CHECK`, not what they set it to.
	@# Two earlier versions both let a typo repair instead of diagnose:
	@#   `= "1"`  sent CHECK=true / CHECK=yes down the REPAIR path;
	@#   `-n …`   still sent `CHECK=` and `CHECK=$UNSET_VAR` there, and an empty
	@#            exported CHECK becomes a make variable too — so someone who
	@#            typed the word CHECK got their staging area discarded.
	@# `origin` distinguishes "defined, possibly empty" from "never mentioned",
	@# which is the actual question. Repair stays reachable only by saying nothing.
	@if [ "$(origin CHECK)" != "undefined" ]; then \
		bash scripts/ops/recover_index.sh --check; \
	else \
		bash scripts/ops/recover_index.sh; \
	fi

.PHONY: dc-status
dc-status: ## Dev Container 狀態查詢（是否 running）
	@python3 scripts/ops/dx_run.py --status

.PHONY: dc-up
dc-up: ## 啟動 Dev Container（若已 running 則 no-op）
	@python3 scripts/ops/dx_run.py --up

.PHONY: dc-run
dc-run: ## 在 Dev Container 內跑任意指令。用：make dc-run CMD="go vet ./..."
	@if [ -z "$(CMD)" ]; then echo "❌ CMD is required. e.g. make dc-run CMD=\"go test ./...\""; exit 1; fi
	@bash scripts/ops/dx-run.sh $(CMD)

.PHONY: dc-test
dc-test: ## 在 Dev Container 內跑 pytest（xdist -n auto；可選 ARGS="-k foo"；單檔 debug 加 ARGS="-n 0"）
	## 容器是 Linux、xdist 已預裝，平行沒有 host 那種 AV / spawn 成本——
	## 之前這裡是 serial，主路徑反而比 `make test` 慢。ARGS 在後面，
	## `-n 0` 可覆蓋回 serial（pytest 取最後一個 -n）。
	@bash scripts/ops/dx-run.sh pytest -n auto $(ARGS)

.PHONY: dc-go-test
dc-go-test: ## 在 Dev Container 內跑 Go tests（預設全 CI module；MOD= / PKG= 縮小範圍；Go 僅在 container 內可用）
	@# Root 無 go.work——go test 必須逐 module 跑；module 對照表（與 ci.yml
	@# go-tests-* jobs 同步）維護在 scripts/ops/dc_go_test.sh。用法：
	@#   make dc-go-test                          # exporter + tenant-api + am-inhibit + da-read + receiver + bench-filter 全跑
	@#   make dc-go-test MOD=tenant-api           # 單 module
	@#   make dc-go-test PKG=./internal/rbac/...  # 單 package（module 自動推斷，秒級）
	@#   make dc-go-test MOD=tenant-api ARGS="-run TestX -v"
	@# 增量：本機 go test 靠 Go build/test cache 天然增量（只重跑受改動影響的
	@# package）——勿加 -count=1（CI-only：防 cache 遮 flake，ci.yml 已有）。
	@# 同理 -race 與 tenant-api 的 -tags forge_e2e compile-check 亦為 CI-only；
	@# 本機需要時 ARGS="-race"。
	@# ⚠️ Trap #62：dx-run 恆定作用於主 worktree 掛載——在 claude worktree
	@# 編輯後直接跑會測到主 worktree 的舊 code（假綠）；同步工作流見
	@# testing-playbook.md §7（Dev Container mount scope）。
	@bash scripts/ops/dx-run.sh bash scripts/ops/dc_go_test.sh $(if $(MOD),--mod $(MOD)) $(if $(PKG),--pkg $(PKG)) $(if $(ARGS),-- $(ARGS))

.PHONY: test-am-inhibit
test-am-inhibit: ## 驗手寫 Alertmanager config 的 inhibit 語意（#1132 防再犯；Go 僅在 container 內可用）
	@# amtool check-config 只驗語法，對「抑制規則語意錯誤」全綠——#1132 的
	@# dedup 規則因此壞了兩年沒被發現。這支用 Alertmanager 自己的 matcher
	@# 實作評估 try-local/alertmanager.yml + k8s configmap 的實際抑制行為。
	@bash scripts/ops/dx-run.sh bash -c 'cd tests/alertmanager-inhibit && go test ./... -count=1'

.PHONY: api-docs
api-docs: ## Generate OpenAPI spec from tenant-api swag annotations (TRK-221)
	@# Generated artefacts (docs/swagger.json, swagger.yaml) are committed to
	@# git so CI can drift-check via `make api-docs && git diff --exit-code
	@# components/tenant-api/docs/`. The steps (and the swag pin) live in the
	@# script, which CI runs too; edit the @Router / @Success / @Failure
	@# annotations in handler/* — never the generated files by hand.
	@bash scripts/ops/dx-run.sh bash scripts/ops/gen_tenant_api_docs.sh

.PHONY: contract-test
contract-test: ## 跑 schemathesis 契約測試 (TRK-222) — build → start tenant-api → fuzz spec
	@# Runner builds tenant-api, starts it on a random port, runs schemathesis
	@# against components/tenant-api/docs/swagger.json, tears down. CONTRACT_MAX_EXAMPLES
	@# defaults to 10 (CI-friendly); bump for local investigation. schemathesis
	@# is pinned in tests/contract/requirements.txt (SSOT with CI, #1158) so
	@# local runs match CI exactly; pip no-ops when the pin is already satisfied.
	@bash scripts/ops/dx-run.sh bash -c '\
		set -o pipefail; \
		pip install -q -r tests/contract/requirements.txt 2>&1 | tail -3 || exit 1; \
		REPO_ROOT=/workspaces/vibe-k8s-lab python3 tests/contract/run_contract_tests.py'

.PHONY: fuse-reset
fuse-reset: ## FUSE cache 重建 (Level 1+3) — 遇到 phantom lock / 檔案殘影時用
	@echo "=== FUSE Cache Reset: Level 1 → Level 3 ==="
	@echo ""
	@echo "[Level 1] Flush Cowork VM dentry/inode cache"
	@sync 2>/dev/null || true
	@if echo 2 | sudo -n tee /proc/sys/vm/drop_caches >/dev/null 2>&1; then \
		echo "  ✓ drop_caches=2"; \
	else \
		echo "  ⚠ no sudo → skip (VM kernel cache untouched)"; \
	fi
	@echo ""
	@echo "[Level 3a] 關 VS Code Git 背景掃描"
	@python3 scripts/session-guards/vscode_git_toggle.py off 2>/dev/null || true
	@echo ""
	@echo "[Level 3b] 列出 stale .git/*.lock（不刪）、修 HEAD"
	@bash scripts/session-guards/git_check_lock.sh --clean 2>/dev/null || true
	@echo ""
	@echo "[Level 3c] Kill 殘留 port-forward"
	@-pkill -f "[k]ubectl.*port-forward" 2>/dev/null; true
	@echo ""
	@echo "=== 若仍有殘影，手動執行以下層級 ==="
	@echo "  Level 2 (最實用): Cowork UI 把資料夾 unmount → 重選"
	@echo "  Level 4 (核彈):   make session-cleanup → 關 Cowork 桌面 → 重開"
	@echo "  Level 5 (診斷):   Windows 端 handle64.exe -accepteula vibe-k8s-lab"
	@echo ""
	@echo "詳細說明: docs/internal/windows-mcp-playbook.md §修復層 B"
	@echo ""
	@echo "驗證："
	@echo "  ls -la .git/ | grep -E 'lock|index'   # 應無 *.lock"
	@echo "  git status -sb                         # 應無殘影檔"

.PHONY: install-fuse-gitconfig
install-fuse-gitconfig: ## 安裝 FUSE Git 調優設定到 ~/.gitconfig-fuse-tuning
	@cp scripts/ops/gitconfig-fuse-tuning.sample ~/.gitconfig-fuse-tuning
	@case "$$(git config --global --get-all include.path 2>/dev/null)" in *fuse-tuning*) installed=1;; *) installed=0;; esac; \
	if [ "$$installed" = 0 ]; then \
		git config --global --add include.path ~/.gitconfig-fuse-tuning; \
		echo "✅ 已安裝 FUSE Git 調優（~/.gitconfig include）"; \
	else \
		echo "✅ FUSE Git 調優已存在"; \
	fi

.PHONY: playbook-freshness
playbook-freshness: ## 檢查 Playbook 知識退火狀態（verified-at-version 是否跨版本過久）
	@python3 scripts/tools/lint/check_playbook_freshness.py

.PHONY: port-forward
port-forward: ## 啟動 Port-Forward (9090, 3000, 9093, 8080)
	@echo "Prometheus:9090 | Grafana:3000 | Alertmanager:9093 | Exporter:8080"
	@(trap 'kill 0' SIGINT; \
	  kubectl port-forward -n monitoring svc/prometheus 9090:9090 & \
	  kubectl port-forward -n monitoring svc/grafana 3000:3000 & \
	  kubectl port-forward -n monitoring svc/alertmanager 9093:9093 & \
	  kubectl port-forward -n monitoring svc/threshold-exporter 8080:8080 & \
	  wait)

# ----------------------------------------------------------
# 負載注入 (Phase 6: Load Injection)
# ----------------------------------------------------------
.PHONY: load-connections
load-connections: ## 負載注入: 連線數風暴 (使用: make load-connections TENANT=db-a)
	@./scripts/run_load.sh --tenant $(TENANT) --type connections

.PHONY: load-cpu
load-cpu: ## 負載注入: CPU 與慢查詢 (使用: make load-cpu TENANT=db-a)
	@./scripts/run_load.sh --tenant $(TENANT) --type cpu

.PHONY: load-stress
load-stress: ## 負載注入: 容器 CPU 極限 (使用: make load-stress TENANT=db-a)
	@./scripts/run_load.sh --tenant $(TENANT) --type stress-ng

.PHONY: load-composite
load-composite: ## 負載注入: 複合負載 connections+cpu (使用: make load-composite TENANT=db-a)
	@./scripts/run_load.sh --tenant $(TENANT) --type composite

.PHONY: load-cleanup
load-cleanup: ## 負載注入: 清除所有壓測資源
	@./scripts/run_load.sh --cleanup

.PHONY: load-demo
load-demo: ## 負載注入: 完整 Demo (stress-ng + connections → alert → cleanup)
	@echo "=== Load Demo: stress-ng + connections → verify alerts → cleanup ==="
	@./scripts/run_load.sh --tenant $(TENANT) --type stress-ng
	@./scripts/run_load.sh --tenant $(TENANT) --type connections
	@echo ""
	@echo "Load started. Monitor alerts:"
	@echo "  kubectl port-forward svc/prometheus 9090:9090 -n monitoring"
	@echo "  curl -s localhost:9090/api/v1/alerts | python3 -m json.tool"
	@echo ""
	@echo "Cleanup when done: make load-cleanup"

.PHONY: baseline-discovery
baseline-discovery: ## Baseline Discovery: 觀測指標 + 建議閾值 (使用: make baseline-discovery TENANT=db-a)
	@python3 ./scripts/tools/ops/baseline_discovery.py --tenant $(TENANT) --prometheus http://localhost:9090

# ⛔ This default is the repo's DEVELOPMENT SAMPLE tree (`db-a` / `db-b` are
# reference templates that ship in neither the chart nor the image). A
# customer must override it — `make configmap-assemble CONFDIR=...` — and
# scripts/ops/configmap_assemble.sh HARD-REFUSES this default unless
# `ALLOW_SAMPLE_CONFDIR=1` says the samples really are the intent (#1797).
CONFDIR := components/threshold-exporter/config/conf.d
# ⛔ Exported so the recipe can read it as a SHELL variable (`"$$CONFDIR"`)
# instead of having make paste its VALUE into the command text. A pasted
# value is text the shell then parses: `CONFDIR='/srv/`id`/conf.d'` ran the
# command substitution. A command-line `CONFDIR=...` is exported by make
# anyway; this line is what covers the default above.
export CONFDIR
# One value for both sharded targets: the dry run has to be able to ask
# about the same directory the real run writes into, or its green means
# something narrower than the operator reads it as (#1794).
SHARDED_OUTDIR := .build/config-dir
# assembler-render's own directory (#1832): it writes tenant files of the
# same shape as a sharded assembly, so sharing SHARDED_OUTDIR made one
# target's output read as the other's leftovers (sharded-assemble refuses
# a tenant id that is already there). Never the same value as SHARDED_OUTDIR
# (tests/ops/test_assemble_config_dir.py::TestAssemblerRenderHasItsOwnDirectory).
ASSEMBLER_OUTDIR := .build/assembler-config-dir
# The CR assembler-render renders when none is given (#4960): the repo's
# example, so a bare `make assembler-render` renders something real instead
# of handing --render-cr an empty string. The help line names the same path
# (tests/ops/test_assemble_config_dir.py::TestAssemblerRenderDefaultCr).
CR ?= k8s/crd/examples/example-thresholdconfig.yaml
# Where configmap-assemble writes configmaps.yaml and values.yaml. Exported
# for the same reason as CONFDIR: the recipe reads it as a shell variable.
CONFIGMAP_OUTDIR := .build/threshold-config
export CONFIGMAP_OUTDIR

.PHONY: configmap-assemble
configmap-assemble: ## 從 conf.d/ 產生 ADR-042 的不可變 ConfigMap 切片與 helm values 片段（.build/threshold-config/configmaps.yaml、values.yaml；使用: make configmap-assemble CONFDIR=/path/to/your/conf.d；產生器是 da-guard confd-split，DA_GUARD_BINARY 未設且 PATH 上沒有時從本 checkout 建；輸出目錄可用 CONFIGMAP_OUTDIR= 改）
	@# ⛔ Selection, refusals and quoting live in da-guard confd-split; the
	@# shell never touches a file name here, and make pastes no value into
	@# this command (CONFDIR is read as the exported shell variable). The
	@# wrapper script adds the sample-tree refusal (#1797) and is its own
	@# line so it can fail the target. This recipe needs NO make expansion
	@# at all, including in these comments -- make expands a recipe comment
	@# before `#` ever reaches the shell, so a function call written here
	@# would RUN. `TestTheRecipeIsInertToMakeAndToTheShell` holds both halves.
	@bash scripts/ops/configmap_assemble.sh "$$CONFDIR" "$$CONFIGMAP_OUTDIR"

.PHONY: assembler-render
assembler-render: ## CRD Assembler: 離線渲染 CR → YAML (使用: make assembler-render [CR=<CR 檔>]；預設 CR=k8s/crd/examples/example-thresholdconfig.yaml)
	@mkdir -p $(ASSEMBLER_OUTDIR)
	@# #2476: --render-cr 以 da-crdecode（Kubernetes client 的 YAML→JSON）解碼 CR；
	@# ADR-036 §2（#2906）：寫入前以 da-guard parse-tree 確認渲染結果。兩支都照
	@# DA_*_BINARY 慣例：已設就用、不建（prerequisite 在下方 DA_*_PREREQ 定義處補掛）。
	@$(DA_CRDECODE_ENV) $(DA_GUARD_ENV) \
		python3 ./scripts/tools/ops/da_assembler.py \
		--render-cr $(CR) --config-dir $(ASSEMBLER_OUTDIR)
	@echo "✓ rendered to $(ASSEMBLER_OUTDIR)/"

.PHONY: assembler-install-crd
assembler-install-crd: ## CRD Assembler: 安裝 ThresholdConfig CRD（不含 RBAC：da-assembler --once 用執行者的 kubeconfig 身分）
	@kubectl apply -f k8s/crd/thresholdconfig-crd.yaml
	@echo "✓ CRD installed"

# da-guard（#2115）：validate-config 的 profiles 列經 da-guard 讀 exporter 的答案，
# 沒有它該列 FAIL、結束碼 2；policy_dsl 列只在有 policy 規則時才讀租戶，那時才同樣
# FAIL。repo 內從本 checkout 的 Go 原始碼建（與 tests/conftest.py 的
# da_guard_binary 同一支 $(GO_BUILD)），輸出在 gitignore 的 .build/。每次都重建：
# go 的 build cache 讓沒改動時只花一秒左右，而「沿用上次建的」會在 Go 原始碼改過
# 之後悄悄驗舊的語意。
DA_GUARD_BUILD := $(CURDIR)/.build/da-guard
# #3425：repo 內每一次 `go build` 都經 scripts/ops/go_build.sh——建置旗標
# （CGO_ENABLED=0、-trimpath、-ldflags "-s -w"）只寫在那裡，映像、release、CI、測試與
# 這裡建出的 binary 同形；每個旗標為何存在見該腳本頂部（⛔ CGO_ENABLED=0 不是風格：
# cgo 版的 pthread stack 計入 RLIMIT_DATA，產生器的判定會量到 thread 數，#3174）。
# 守衛：tests/ops/test_go_build_ssot.py。
GO_BUILD := sh $(CURDIR)/scripts/ops/go_build.sh

.PHONY: da-guard-build
da-guard-build: ## 從本 repo Go 原始碼建 da-guard 到 .build/da-guard（validate-config 等讀取端需要；da-tools 映像已內建）
	@command -v go >/dev/null 2>&1 || { \
		echo "ERROR: go is not on PATH, so da-guard cannot be built from this checkout." >&2; \
		echo "       Install Go (version: components/threshold-exporter/app/go.mod), or set" >&2; \
		echo "       DA_GUARD_BINARY to a da-guard binary (the da-tools image ships one)." >&2; \
		exit 2; }
	@mkdir -p "$(dir $(DA_GUARD_BUILD))"
	@$(GO_BUILD) components/threshold-exporter/app ./cmd/da-guard "$(DA_GUARD_BUILD)"

# tenant-api（ADR-036 §12）：check_admin_config_schema 經 `tenant-api config check`
# 以 server 的解析函式判 `_rbac.yaml`／`_tenant_orgs.yaml`。理由同 da-guard-build：
# 每次都重建，避免沿用舊 binary 驗舊語意。
TENANT_API_BUILD := $(CURDIR)/.build/tenant-api

.PHONY: tenant-api-build
tenant-api-build: ## 從本 repo Go 原始碼建 tenant-api 到 .build/tenant-api（check_admin_config_schema 的 config check 需要）
	@command -v go >/dev/null 2>&1 || { \
		echo "ERROR: go is not on PATH, so tenant-api cannot be built from this checkout." >&2; \
		echo "       Install Go (version: components/tenant-api/go.mod), or set" >&2; \
		echo "       TENANT_API_BINARY to a tenant-api binary (the tenant-api image ships one)." >&2; \
		exit 2; }
	@mkdir -p "$(dir $(TENANT_API_BUILD))"
	@$(GO_BUILD) components/tenant-api ./cmd/server "$(TENANT_API_BUILD)"

# 用哪支 da-guard 只有兩種來源：$DA_GUARD_BINARY 已設（非空白）就用它、不建；
# 否則經 prerequisite 建 .build/da-guard 並用它（沒有 go 時 da-guard-build 印
# ERROR、非零退出）。用 prerequisite 而不是在 recipe 裡呼叫 $(MAKE)，`make -n`
# 才只印指令、不真的建。
# 需要 da-guard 的目標（validate-config；#2115 0-B／B4 起 platform-data 與
# lint-docs 也是：platform-data.json 內嵌的租戶元資料讀 da-guard served-values）
# 一律掛 $(DA_GUARD_PREREQ)、在指令前加 $(DA_GUARD_ENV)。
DA_GUARD_PREREQ := $(if $(strip $(DA_GUARD_BINARY)),,da-guard-build)
DA_GUARD_ENV = DA_GUARD_BINARY="$(if $(strip $(DA_GUARD_BINARY)),$$DA_GUARD_BINARY,$(DA_GUARD_BUILD))"

# da-read／da-crdecode（#3206，ADR-036 §12）：onboard-analyze 讀 Alertmanager 設定，
# 外層 ConfigMap 交給 da-crdecode（kubectl 的讀法）、設定本身交給 `da-read
# alertmanager`（Alertmanager 自己的載入函式），Phase 3 的 prometheus.yml 與
# check_scrape_reachability 讀的 Prometheus ConfigMap 內層交給 `da-read prometheus`
# （Prometheus 自己的 config.Load）；check_admin_config_schema 也以
# da-crdecode 讀 Helm values；讀 Prometheus 規則檔的目標（version-check、
# lint-docs、platform-data、rulepack-configmaps、custom-alerts-compile 與
# 規則表產生器）以 `da-read prometheus-rules` 讀規則檔、da-crdecode 讀外層
# ConfigMap。與 da-guard 同一套：環境變數
# 已設就用它、不建；否則從本 checkout 建到 .build/。da-read 是獨立的 Go module
# （components/da-read），不在 exporter module 裡。
DA_READ_BUILD := $(CURDIR)/.build/da-read
DA_CRDECODE_BUILD := $(CURDIR)/.build/da-crdecode

.PHONY: da-read-build
da-read-build: ## 從本 repo Go 原始碼建 da-read 到 .build/da-read（onboard-analyze 與 scrape-reachability-check 需要；da-tools 映像已內建）
	@command -v go >/dev/null 2>&1 || { \
		echo "ERROR: go is not on PATH, so da-read cannot be built from this checkout." >&2; \
		echo "       Install Go (version: components/da-read/go.mod), or set" >&2; \
		echo "       DA_READ_BINARY to a da-read binary (the da-tools image ships one)." >&2; \
		exit 2; }
	@mkdir -p "$(dir $(DA_READ_BUILD))"
	@$(GO_BUILD) components/da-read . "$(DA_READ_BUILD)"

.PHONY: da-crdecode-build
da-crdecode-build: ## 從本 repo Go 原始碼建 da-crdecode 到 .build/da-crdecode（--render-cr、onboard-analyze 與 check_admin_config_schema 讀 Helm values 需要；da-tools 映像已內建）
	@command -v go >/dev/null 2>&1 || { \
		echo "ERROR: go is not on PATH, so da-crdecode cannot be built from this checkout." >&2; \
		echo "       Install Go (version: components/threshold-exporter/app/go.mod), or set" >&2; \
		echo "       DA_CRDECODE_BINARY to a da-crdecode binary (the da-tools image ships one)." >&2; \
		exit 2; }
	@mkdir -p "$(dir $(DA_CRDECODE_BUILD))"
	@$(GO_BUILD) components/threshold-exporter/app ./cmd/da-crdecode "$(DA_CRDECODE_BUILD)"

# #3206 12d-3：只要 da-crdecode 的目標（讀 Kubernetes manifest／Helm values 的 lint、
# 產生器讀回自己組出的 ConfigMap）掛 $(DA_CRDECODE_PREREQ)、在指令前加 $(DA_CRDECODE_ENV)。
DA_CRDECODE_PREREQ := $(if $(strip $(DA_CRDECODE_BINARY)),,da-crdecode-build)
DA_CRDECODE_ENV = DA_CRDECODE_BINARY="$(if $(strip $(DA_CRDECODE_BINARY)),$$DA_CRDECODE_BINARY,$(DA_CRDECODE_BUILD))"
DA_READ_PREREQ := $(if $(strip $(DA_READ_BINARY)),,da-read-build) $(DA_CRDECODE_PREREQ)
DA_READ_ENV = DA_READ_BINARY="$(if $(strip $(DA_READ_BINARY)),$$DA_READ_BINARY,$(DA_READ_BUILD))" \
	DA_CRDECODE_BINARY="$(if $(strip $(DA_CRDECODE_BINARY)),$$DA_CRDECODE_BINARY,$(DA_CRDECODE_BUILD))"

# 定義在上面、早於 DA_GUARD_PREREQ 的目標：prerequisite 在讀到規則時就展開，
# 所以在這裡補掛（ADR-036 §2：合成 fixture 產生器寫入前經 da-guard parse-tree 確認；
# soak 要擾動的檔取自 da-guard 的索引，#3206）。
bench-e2e: $(DA_GUARD_PREREQ)
perf-datools-baseline: $(DA_GUARD_PREREQ)
soak-readiness: $(DA_GUARD_PREREQ)
assembler-render: $(DA_GUARD_PREREQ) $(DA_CRDECODE_PREREQ)

# Sharded GitOps（#2906）：assemble_config_dir 的 tenant_uniqueness 經 validate-config
# 讀 conf.d、來源與輸出都經 da-guard parse-tree 讀（#3206），兩者都要 da-guard。
.PHONY: sharded-assemble
sharded-assemble: $(DA_GUARD_PREREQ) ## Sharded GitOps: 合併多個 conf.d/ 來源 (使用: make sharded-assemble SOURCES=team-a/conf.d,team-b/conf.d；需要 da-guard：DA_GUARD_BINARY，未設就建 .build/da-guard)
	@mkdir -p .build
	@$(DA_GUARD_ENV) python3 ./scripts/tools/ops/assemble_config_dir.py \
		--sources $(SOURCES) --output $(SHARDED_OUTDIR) \
		--manifest .build/assembly-manifest.json
	@echo "✓ manifest: .build/assembly-manifest.json"

.PHONY: sharded-check
sharded-check: $(DA_GUARD_PREREQ) ## Sharded GitOps: 衝突偵測（dry-run；需要 da-guard：DA_GUARD_BINARY，未設就建 .build/da-guard）
	@$(DA_GUARD_ENV) python3 ./scripts/tools/ops/assemble_config_dir.py \
		--sources $(SOURCES) --output $(SHARDED_OUTDIR) --check

.PHONY: validate-routes
validate-routes: $(DA_GUARD_PREREQ) $(DA_CRDECODE_PREREQ) ## 驗證 Alertmanager route config (CI lint 用；--strict 同 CI，domain-policy 違規 blocking；經 da-guard parse-tree 讀 conf.d：DA_GUARD_BINARY，未設就建 .build/da-guard；組出的 ConfigMap 經 da-crdecode 讀回：DA_CRDECODE_BINARY，未設就建 .build/da-crdecode)
	@$(DA_GUARD_ENV) $(DA_CRDECODE_ENV) python3 ./scripts/tools/ops/generate_alertmanager_routes.py \
		--config-dir components/threshold-exporter/config/conf.d/ --validate --strict

.PHONY: validate-config
validate-config: $(DA_GUARD_PREREQ) $(DA_CRDECODE_PREREQ) ## 一站式配置驗證（各檢查列見 docs/cli-reference.md 的 validate-config；需要 da-guard：DA_GUARD_BINARY，未設就建 .build/da-guard；routes 列經 da-crdecode：DA_CRDECODE_BINARY，未設就建 .build/da-crdecode）
	@$(DA_GUARD_ENV) $(DA_CRDECODE_ENV) python3 ./scripts/tools/ops/validate_config.py \
		--config-dir components/threshold-exporter/config/conf.d/ \
		--rule-packs rule-packs/ \
		--version-check

.PHONY: onboard-analyze
onboard-analyze: $(DA_READ_PREREQ) ## Analyze existing AM/Prometheus configs for onboarding（Alertmanager 設定與 prometheus.yml 經 da-crdecode／da-read 讀：DA_CRDECODE_BINARY／DA_READ_BINARY，未設就建到 .build/）
	@$(DA_READ_ENV) python3 scripts/tools/ops/onboard_platform.py $(ARGS)

# 這個 target 是 pre-tag 唯一的版號閘門——`make pre-tag` 不跑 pytest，所以
# 任何「只有測試抓得到」的守門員對 release 而言等於不存在（#1407 第二輪）。
# 因此以下六種診斷全部由 `--check` 自己在 runtime 判定，不靠 tests/dx/：
#   DRIFT      版號引用落後 SSOT
#   DEAD       規則的 pattern 撈不到（檔案在、句型變了）
#   MISSING    規則指向的檔案不存在
#   GLOB-EMPTY glob 展開到 0 個檔案（整條規則對所有 gate 隱形）
#   GLOB-DEAD  glob 展開到檔案、但整棵樹一個都沒撈到
#   NO-SSOT    某條版號線讀不到 source-of-truth（該線全部規則未被評估）
# `--scope` 過濾後剩 0 條規則會以 exit 2 擋下，不會回報「一致」。
#
# 第二行 `--sync-counts --check` 同一個理由（#1407 第三輪）：計數規則自己的三種
# 診斷——NO-SOURCE（計數來源讀不到）/ DEAD（句型變了撈不到）/ MISSING（檔案不在）
# ——在 repo 內只有 .github/workflows/validate.yaml 的 version-check job 跑得到，
# 而那支 workflow 只有 pull_request 觸發。「只有 PR job 看得到的守門員」對
# release 而言，跟「只有 pytest 看得到」是同一句話：等於不存在。tag 前必須
# 自己跑一次。
.PHONY: version-check
version-check: $(DA_READ_PREREQ) ## 檢查版號一致性 + 計數一致性 (CI lint 用；DRIFT/DEAD/MISSING/GLOB-EMPTY/GLOB-DEAD/NO-SSOT/NO-SOURCE 皆會 fail)
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/bump_docs.py --check
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/bump_docs.py --sync-counts --check

# #3857：計數的寫回入口。直接跑 `bump_docs.py --sync-counts` 在沒有 .build/、
# 也沒設 DA_READ_BINARY 的乾淨樹上會以 exit 2 失敗（da-read was not found）；
# 跟 version-check 一樣掛 $(DA_READ_PREREQ)，缺 da-read／da-crdecode 就先建。
.PHONY: sync-counts
sync-counts: $(DA_READ_PREREQ) ## 把 README／CLAUDE.md 等處的計數寫回與來源一致（只檢查用 make version-check；需要 da-read：DA_READ_BINARY，未設就建 .build/da-read）
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/bump_docs.py --sync-counts

.PHONY: pre-tag
pre-tag: version-check lint-docs lint-image-caveats init-chart-pin-published chart-image-flags wizard-chart-pins-released playbook-freshness-ll changelog-fragments-consumed changelog-release-date draft-advisory-check advisory-patched-check benchmark-report-warn docker-build-all trivy-scan-all ## ⛔ Pre-tag 品質閘門（所有檢查必須通過才能打 tag；benchmark-report + trivy informational）
	@echo ""
	@echo "============================================================"
	@echo "  Pre-tag Gate: version-check ✅  lint-docs ✅  image-caveats ✅  init-chart-pin ✅  chart-image-flags ✅  wizard-chart-pins ✅  playbook-freshness (advisory — read its output above; it never blocks)"
	@echo "  Changelog fragments assembled ✅  Changelog release date (advisory — read its output above)  Draft-advisory check ✅  Advisory patched versions ✅  Docker build (8 self-built images) ✅  Trivy CVE scan (informational)"
	@echo "  Bench baseline: .build/bench-baseline.txt (informational, issue #60 Phase 1)"
	@echo "  Safe to create tags."
	@echo "============================================================"

# --- #2102: every changelog.d/ fragment must be assembled before tagging ---
# The release wrap-up turns changelog.d/ into ## [vX.Y.Z] and deletes the
# fragments. One left on the tagged commit either missed these notes or gets
# assembled again next release; nothing else notices either way.
.PHONY: changelog-fragments-consumed
changelog-fragments-consumed: ## ⛔ 擋住「changelog.d/ 還有沒組裝的片段就打 tag」（#2102）
	@python3 scripts/tools/dx/generate_changelog.py --check-consumed

# --- #4396: the new heading's date is checked against its tag's commit ---
# changelog-tag-parity holds every `## [vX.Y.Z] ... (date)` to the UTC date of
# the commit its tag points to. The wrap-up PR writes that date before the tag
# exists, so it is a guess; --pre-tag prints a ⚠️ when the newest, untagged
# heading is not dated like HEAD (the commit a tag pushed now lands on).
# The date advice itself never blocks (no --ci, so findings exit 0): a wrong
# date is fixed by a PR after the tag, and the gate enforces it on the next
# change to a CHANGELOG file. ⚠️ It still exits 2, and stops pre-tag, when it
# cannot judge at all: no final v* tag, an unreadable tag commit, a shallow
# clone missing tags, or no resolvable diff base — fetch the tags and rerun.
.PHONY: changelog-release-date
changelog-release-date: ## 提示新版段落日期與 HEAD commit 的 UTC 日期不符（advisory；#4396）
	@python3 -X utf8 scripts/tools/lint/check_changelog_tag_parity.py --pre-tag

# --- #1269 / TRK-354: unpublished draft security advisory gate ---
# WHY THIS IS A MAKE TARGET AND NOT ONLY A CHECKLIST LINE: a draft advisory
# appears in NO list a maintainer routinely scans — not issues, not PRs — and
# GitHub has no expiry or staleness reminder for it. So "we'll publish it with
# the next release" is a decision that nothing will ever wake you up about.
# The one event guaranteed to happen is the release itself, which is why the
# check hangs off pre-tag. `vibe-release` Rule 4 already described this, but a
# skill only fires when an agent invokes it — a human running `make pre-tag`
# got no check at all. Codified beats documented (#1295 fold-in).
#
# FAIL-CLOSED, deliberately, in BOTH directions:
#   * drafts exist        -> abort, print them, make the maintainer decide
#   * gh missing / query fails -> abort too. A release that silently skipped
#     this check is precisely the failure mode above; "couldn't ask" must not
#     read as "nothing to publish".
# Escape hatch is explicit and recorded in the shell history, mirroring the
# `acknowledgeDataMove` precedent: ADVISORY_ACK=1 make pre-tag
#
# ⛔ `--paginate` IS LOAD-BEARING, not tidiness. `gh api` returns one page
# (30) by default, so without it a repo with more advisories than that would
# have its later drafts silently omitted and this gate would report "none" —
# a fail-OPEN, in the one direction every other branch here is careful to
# avoid. (Verified: --paginate composes with --jq, applying the filter per
# page and concatenating.)
#
# ⚠️ HONEST BOUNDARY — this covers the LOCAL path only. `release.yaml`
# triggers on tag push, and nothing mechanically requires `make pre-tag` to
# have run first, so `git push origin <tag>` still reaches the release
# workflow without ever consulting this check. That is a strictly smaller
# hole than before (the check previously existed only as a skill instruction
# that fired when an agent invoked it), but it is NOT full enforcement: for
# that the same query has to run inside release.yaml ahead of any build/push
# step, which changes release semantics (a tag would then be able to exist
# with no release behind it) and needs its own decision on what the CI-side
# equivalent of ADVISORY_ACK should be. Raised by review on #1324; not folded
# in here because it is a change to the release path, not to this gate.
.PHONY: draft-advisory-check
draft-advisory-check: ## ⛔ 擋住「有未發布 draft advisory 就打 tag」（#1269；ADVISORY_ACK=1 可明示略過）
	@# ⛔ ONE shell for the whole recipe. Each `@` line in a Makefile is its own
	@# shell, so an `exit 0` on an early line aborts only THAT shell and make
	@# happily runs the next one — the first version of this gate had the ack
	@# branch on its own line and ADVISORY_ACK=1 did nothing (caught by running
	@# it, not by reading it).
	@if [ "$$ADVISORY_ACK" = "1" ]; then \
		echo "⚠️  draft-advisory-check: 由 ADVISORY_ACK=1 明示略過"; \
	elif ! command -v gh >/dev/null 2>&1; then \
		echo "❌ draft-advisory-check: 找不到 gh CLI，無法查詢 draft advisory。"; \
		echo "   這一項刻意 fail-closed：查不到 ≠ 沒有。裝 gh 或 ADVISORY_ACK=1 明示略過。"; \
		exit 1; \
	elif ! drafts=$$(gh api --paginate repos/{owner}/{repo}/security-advisories \
			--jq '.[] | select(.state=="draft") | .ghsa_id + " | " + .summary' 2>/dev/null); then \
		echo "❌ draft-advisory-check: gh api 查詢失敗（權限不足或網路問題）。"; \
		echo "   需要能讀 security advisories 的 token；或 ADVISORY_ACK=1 明示略過。"; \
		exit 1; \
	elif [ -n "$$drafts" ]; then \
		echo "❌ draft-advisory-check: 有未發布的 draft advisory —"; \
		echo "$$drafts" | sed 's/^/     /'; \
		echo "   對照它的觸發條件決定是否隨這次 release 發布（通常還要回填 patched_versions）。"; \
		echo "   決定「這次不發」也可以，但要是一個決定：ADVISORY_ACK=1 make pre-tag"; \
		exit 1; \
	else \
		echo "✅ draft-advisory-check: 無未發布 draft advisory"; \
	fi

# --- #1269: every advisory row's patched_versions must exist in its version space ---
# GitHub validates neither version field for ecosystem `other`, so a row can
# name a version that was never published, or stay empty after the fix
# shipped. Runs WITHOUT regard to ADVISORY_ACK: that acknowledges "drafts are
# not published now", not "their rows may be wrong". Fail-closed both ways
# (rc 2 when it cannot ask). ⚠️ It cannot fail the release that CREATES the
# fixed version (not published yet at pre-tag); a forgotten fill fails the
# next pre-tag. Needs gh, network to ghcr.io, and a non-shallow clone for
# git-only chart rows.
.PHONY: advisory-patched-check
advisory-patched-check: ## ⛔ 擋住「advisory 的 patched 版號不存在，或修正版已發布卻沒回填」（#1269）
	@python3 -X utf8 scripts/tools/dx/check_advisory_patched_versions.py

# --- #474 Layer 2: local pre-tag Docker build + Trivy gate ---
# release.yaml builds 5 of these 7 images at tag push; building them locally in
# pre-tag catches #472/#473-class build breaks BEFORE the tag, not after.
# ⚠️ federation-audit-sidecar ships INSIDE a Helm chart and is never published,
# so release.yaml never builds it at all (#1337); it is built here, by
# component-docker-build.yaml and by the nightly scan.
# (Until #1278 D1 federation-audit-sidecar also compiled mtail and was rebuilt
# by the federation-e2e compose stack; it is Alpine + logrotate now.) pre-tag already reaches the network for
# recipe-preview's promtool tarball and tenant-api's `go mod download`, so this
# is not a new class of failure — just a slower step.
# Needs docker (buildx) + trivy on PATH — run on the maintainer machine /
# dev container, not a bare host. docker-build-all is a HARD gate (build
# failure aborts pre-tag); trivy-scan-all is informational (prints CVEs but
# does not block — same stance as Layer 1 / #448).
# ⛔ The image list here is pinned against nightly-image-scan.yaml,
# component-docker-build.yaml and the Dockerfile inventory by
# test_selfbuilt_matrix_covers_every_dockerfile (#1337) — adding a build here
# without adding it there (or vice versa) is a hard test failure, by design.
.PHONY: docker-build-all trivy-scan-all
docker-build-all: ## 建 7 個 self-built image（local --load，無 push；#474 Layer 2）
	@docker buildx build --load -t local-test:threshold-exporter -f components/threshold-exporter/app/Dockerfile .
	@docker buildx build --load -t local-test:da-portal -f components/da-portal/Dockerfile .
	@docker buildx build --load -t local-test:tenant-api -f components/tenant-api/Dockerfile .
	@# recipe-preview：context=repo root；multi-arch Dockerfile 用 buildx 注入的 TARGETARCH
	@# 選對應 promtool tarball + per-arch SHA（單平台 --load 即 host arch）。
	@docker buildx build --load -t local-test:recipe-preview -f components/recipe-preview/Dockerfile .
	@# da-tools：stub build.sh-assembled tools/ + 預編 Go binary（COPY-path smoke，不編 Go；
	@# Dockerfile 只 COPY+chmod 不執行 binary，故 stub 可驗 COPY 路徑 / 語法）。
	@# #463 multi-arch：Dockerfile 改 COPY 帶 arch 後綴（da-guard.<arch>），stub 須對應。
	@# 哪幾顆 binary 只有一份清單：components/da-tools/app/go-binaries.txt。
	@mkdir -p components/da-tools/app/tools
	@bins="$$(sh scripts/ops/da_tools_go_binaries.sh)" && for b in $$bins; do for a in amd64 arm64; do touch "components/da-tools/app/$$b.$$a"; done; done
	@docker buildx build --load -t local-test:da-tools components/da-tools/app
	@# 隨 chart 出貨、從不發布的自建 image（#1337）——build context 就是它自己的目錄。
	@docker buildx build --load -t local-test:federation-audit-sidecar helm/federation-gateway/audit-sidecar
	@# try-local 的產生器服務 runtime（#2903）：只給 demo compose 用、從不發布。
	@# build context 是 repo root：da-guard stage 從 exporter 的 Go 建置（#3530）。
	@docker buildx build --load -t local-test:try-local-generator -f try-local/generator/Dockerfile .

# Trivy 版本釘：與 .github/workflows/** 每個 trivy-action 的 `version:`、
# .devcontainer/install-trivy.sh 同版（tests/shared/test_toolchain_pin_parity.py）。
# 本地與 CI 的 trivy 不同版，偵測邏輯就不同，pre-tag 看到的 CVE 清單對不上 CI——
# 所以版本不符時明講，不靜默用 PATH 上剛好有的那支。
TRIVY_VERSION := 0.74.0

trivy-scan-all: docker-build-all ## Trivy CVE scan 7 個 image（informational：印出但不擋，#448）
	@# informational 指的是「CVE finding 不擋」（--exit-code 0）；trivy 沒裝、或掃描本身
	@# 失敗（映像不在、DB 抓不到）都是沒掃到，不是沒 finding，要非零退出（#5021 B6）。
	@if ! command -v trivy >/dev/null 2>&1; then \
	  echo "❌ 沒有 trivy：什麼都沒掃（bash .devcontainer/install-trivy.sh 裝 CI 同版 $(TRIVY_VERSION)）"; \
	  exit 1; \
	fi; \
	have=$$(trivy --version 2>/dev/null | awk '/^Version:/ && v == "" {v = $$2} END {print v}'); \
	if [ "$$have" != "$(TRIVY_VERSION)" ]; then \
	  echo "⚠️  本地 trivy $${have:-<讀不到版號>} ≠ CI 釘的 $(TRIVY_VERSION)：CVE 結果可能與 CI 不同（bash .devcontainer/install-trivy.sh 裝同版）"; \
	fi
	@rc=0; \
	for img in threshold-exporter da-portal tenant-api da-tools recipe-preview federation-audit-sidecar try-local-generator; do \
	  echo "[trivy] local-test:$$img"; \
	  trivy image --severity HIGH,CRITICAL --ignore-unfixed --exit-code 0 local-test:$$img || { echo "❌ local-test:$$img 掃描失敗"; rc=1; }; \
	done; \
	exit $$rc

.PHONY: playbook-freshness-ll
playbook-freshness-ll: ## 檢查 Playbook + LL 條目知識退火狀態（pre-tag 時自動執行）
	@python3 scripts/tools/lint/check_playbook_freshness.py --scan-ll

.PHONY: verify-release
verify-release: ## 驗證 tools/v* release artefact (sha256 + cosign keyless). 用：make verify-release TAG=tools/v2.8.0 ARTEFACT=da-parser-linux-amd64.tar.gz
	@if [ -z "$(TAG)" ] || [ -z "$(ARTEFACT)" ]; then \
		echo "Usage: make verify-release TAG=tools/v2.8.0 ARTEFACT=da-parser-linux-amd64.tar.gz"; \
		echo "       (optional: DOWNLOAD_DIR=./tmp QUIET=1)"; \
		exit 2; \
	fi
	@bash scripts/tools/dx/verify_release.sh \
		--tag "$(TAG)" \
		--artefact "$(ARTEFACT)" \
		$(if $(DOWNLOAD_DIR),--download-dir $(DOWNLOAD_DIR)) \
		$(if $(QUIET),--quiet)

.PHONY: generate-fixtures
generate-fixtures: $(DA_GUARD_PREREQ) ## 產生合成 Tenant Fixture 供基準測試用 (使用: make generate-fixtures ARGS="--count 100 --layout flat"；寫入前經 da-guard parse-tree 確認：DA_GUARD_BINARY，未設就建 .build/da-guard)
	@$(DA_GUARD_ENV) python3 ./scripts/tools/dx/generate_tenant_fixture.py $(ARGS)

.PHONY: describe-tenant
describe-tenant: ## 展開 Tenant 有效配置（含 _defaults.yaml 繼承）(使用: make describe-tenant ARGS="<tenant-id> --conf-d conf.d/ --show-sources")
	@bash scripts/ops/with_da_binaries.sh python3 ./scripts/tools/dx/describe_tenant.py $(ARGS)

.PHONY: migrate-conf-d
migrate-conf-d: ## 遷移 flat conf.d/ 至分層結構 (使用: make migrate-conf-d ARGS="--conf-d conf.d/ --dry-run")
	@python3 ./scripts/tools/dx/migrate_conf_d.py $(ARGS)

.PHONY: generate-alert-reference
generate-alert-reference: $(DA_READ_PREREQ) ## 從 Rule Pack YAML 產生 ALERT-REFERENCE.md（預設直接寫檔；--dry-run 只印、--check 偵測 drift）
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/generate_alert_reference.py $(ARGS)

.PHONY: generate-nav
generate-nav: ## 印一份 MkDocs nav 草稿（只讀、rc 恆 0；漏收文件的閘門在 mkdocs.yml 的 validation.nav.*，不在這支工具）
	@python3 ./scripts/tools/dx/generate_nav.py

.PHONY: generate-rule-pack-readme
generate-rule-pack-readme: $(DA_READ_PREREQ) ## 從 Rule Pack YAML 重新產生並寫入 rule-packs/README.md（本目標固定 --update）。dry-run 是不帶旗標直接跑腳本；drift 偵測走 validate_all.py 的 --check，不經由本目標
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/generate_rule_pack_readme.py --update

.PHONY: byo-rulepack-table
byo-rulepack-table: $(DA_READ_PREREQ) ## 重新產生 BYO Prometheus 文件內的規則包表（#1267；sentinel 就地注入；規則檔經 da-read：DA_READ_BINARY，未設就建 .build/da-read（DA_READ_PREREQ／DA_READ_ENV 已含 da-crdecode）；Deployment 經 da-crdecode 讀：DA_CRDECODE_BINARY，未設就建 .build/da-crdecode）
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/generate_byo_rulepack_table.py --generate --lang all

.PHONY: datools-command-docs
datools-command-docs: ## 依 entrypoint.py 的 STAGES／COMMANDS 重新產生 da-tools README §4 命令表，並依階段重排 cli-reference 的命令章節（#4777）
	@python3 ./scripts/tools/dx/generate_datools_command_docs.py --generate

.PHONY: platform-data
platform-data: $(DA_GUARD_PREREQ) $(DA_READ_PREREQ) ## 產生 docs/assets/platform-data.json（含嵌入的 Tenant Metadata；需要 da-guard：DA_GUARD_BINARY，未設就建 .build/da-guard；規則檔經 da-read：DA_READ_BINARY，未設就建 .build/da-read（DA_READ_PREREQ／DA_READ_ENV 已含 da-crdecode）；Helm／k8s 檔經 da-crdecode：DA_CRDECODE_BINARY，未設就建 .build/da-crdecode）
	@$(DA_GUARD_ENV) $(DA_READ_ENV) python3 ./scripts/tools/dx/generate_platform_data.py $(if $(RELEASE_CHARTS),--release-charts)

.PHONY: renovate-fixup
renovate-fixup: $(DA_CRDECODE_PREREQ) ## 在 Renovate「third-party container images」或「Prometheus」PR 分支上補齊它寫不到的連動修改（da-read go.sum、oauth2-proxy 測試函式庫、federation-e2e／try-local compose、platform-data＋portal IMAGE_MIRROR＋dist；#3799；promtool 的版號與 sha256 改成部署的 Prometheus 版，#4958）。需要 go 與 make；剩下的紅燈是上游 API 變更，要人修
	@$(DA_CRDECODE_ENV) python3 ./scripts/tools/dx/renovate_fixup.py

.PHONY: rulepack-configmaps
rulepack-configmaps: $(DA_READ_PREREQ) ## 從 rule-packs/ 重生 k8s/03-monitoring/configmap-rules-*.yaml
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/generate_rulepack_configmaps.py

.PHONY: crd-schemas
crd-schemas: $(DA_CRDECODE_PREREQ) ## 從釘住版本的上游 CRD 重生 docs/schemas/crd/（需網路；不在 pre-commit 上；CRD 經 da-crdecode 讀）
	@$(DA_CRDECODE_ENV) python3 ./scripts/tools/dx/generate_crd_schemas.py

.PHONY: crd-schemas-check
crd-schemas-check: $(DA_CRDECODE_PREREQ) ## 只比對上游 CRD 是否已在同一個 ref 上改動過（需網路；CRD 經 da-crdecode 讀）
	@$(DA_CRDECODE_ENV) python3 ./scripts/tools/dx/generate_crd_schemas.py --check

.PHONY: rulepack-configmaps-check
rulepack-configmaps-check: $(DA_READ_PREREQ) ## 驗 configmap 副本與 rule-packs/ 源語意一致（drift guard）
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/generate_rulepack_configmaps.py --check

.PHONY: rulepack-regen
rulepack-regen: $(DA_GUARD_PREREQ) $(DA_READ_PREREQ) ## 改了 rule-packs/（pack 或 threshold-registry.yaml）後的單一重生入口：依序跑 registry --regen、presence --write、maintenance 子句、ConfigMap 副本、rule-pack README、ALERT-REFERENCE、stats、BYO 表、platform-data。基線檔（vmalert coverage、percent render）刻意不在內：它們記的是要人判斷的缺口
	@$(DA_GUARD_ENV) $(DA_READ_ENV) python3 ./scripts/tools/lint/check_threshold_registry.py --regen
	@$(DA_GUARD_ENV) $(DA_READ_ENV) python3 ./scripts/tools/_lib_exporter_presence.py --write
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/generate_rulepack_derived.py
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/generate_rulepack_configmaps.py
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/generate_rule_pack_readme.py --update
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/generate_alert_reference.py
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/generate_rule_pack_stats.py --generate --lang all
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/generate_byo_rulepack_table.py --generate --lang all
	@$(DA_GUARD_ENV) $(DA_READ_ENV) python3 ./scripts/tools/dx/generate_platform_data.py

.PHONY: rulepack-promtool-test
rulepack-promtool-test: ## promtool 行為單元測試（rule pack 告警 fire/no-fire 契約）
	@promtool test rules tests/rulepacks/*_test.yaml

.PHONY: rulepack-vmalert-test
rulepack-vmalert-test: ## vmalert-tool（MetricsQL 引擎）跑全 rule-pack 告警測試 + 偏差登記簿 gate（VM 後端 for:/range-fn cold-start 分歧，補 promtool 盲區；需 vmalert-tool 在 PATH 或 /tmp/vm/）
	@python3 -m pytest tests/rulepacks/test_vm_alert_parity.py -q

.PHONY: rulepack-pint
rulepack-pint: ## pint 規則靜態檢查（alerts/template label-flow gate；CI gate 為 Lint Rule Packs job）
	@python3 ./scripts/tools/lint/check_pint.py

.PHONY: custom-alerts-compile
custom-alerts-compile: $(DA_GUARD_PREREQ) $(DA_READ_PREREQ) ## 從 LIVE conf.d 的 _custom_alerts 編譯部署 pack（ADR-024 能力 B，#741 S3b；照 exporter 送出的編譯，#3042；需要 da-guard：DA_GUARD_BINARY，未設就建 .build/da-guard）
	@$(DA_GUARD_ENV) $(DA_READ_ENV) python3 ./scripts/tools/dx/compile_custom_alerts.py --config-dir components/threshold-exporter/config/conf.d --out $(CURDIR)/rule-packs/rule-pack-custom-alerts.yaml

.PHONY: custom-alerts-compile-check
custom-alerts-compile-check: $(DA_GUARD_PREREQ) $(DA_READ_PREREQ) ## 驗證 committed rule-pack-custom-alerts.yaml 與 LIVE conf.d 源同步（#741 S3b drift gate；需要 da-guard）
	@$(DA_GUARD_ENV) $(DA_READ_ENV) python3 ./scripts/tools/dx/compile_custom_alerts.py --config-dir components/threshold-exporter/config/conf.d --check

.PHONY: runtime-canary-compile
runtime-canary-compile: $(DA_GUARD_PREREQ) $(DA_READ_PREREQ) ## 從 tests/rulepacks/runtime-canary-recipe/ 重產 runtime canary 的編譯規則（#3679；需要 da-guard）
	@$(DA_GUARD_ENV) $(DA_READ_ENV) python3 ./scripts/tools/dx/compile_custom_alerts.py --config-dir tests/rulepacks/runtime-canary-recipe --out $(CURDIR)/tests/rulepacks/runtime-canary.compiled.rules.yaml

.PHONY: runtime-canary-compile-check
runtime-canary-compile-check: $(DA_GUARD_PREREQ) $(DA_READ_PREREQ) ## 驗證 runtime canary 的編譯規則與 recipe 經編譯器的輸出一致（#3679 drift gate；需要 da-guard）
	@$(DA_GUARD_ENV) $(DA_READ_ENV) python3 ./scripts/tools/dx/compile_custom_alerts.py --check --config-dir tests/rulepacks/runtime-canary-recipe --out tests/rulepacks/runtime-canary.compiled.rules.yaml

.PHONY: recipe-contract
recipe-contract: ## 從 pkg/config/recipe_contract.json 產生 schema、portal、_lib_constants.py、rule-packs/recipes 的 recipe 副本（#3229）
	@python3 ./scripts/tools/dx/gen_recipe_contract.py --update

.PHONY: recipe-contract-check
recipe-contract-check: ## 驗證 recipe 副本與 recipe_contract.json 同步（#3229 drift gate）
	@python3 ./scripts/tools/dx/gen_recipe_contract.py --check

.PHONY: tenant-id-json
tenant-id-json: ## 從 tenant-config schema 的 definitions.tenantId 生成 tenant-id.json（ADR-035 §2；committed artifact，Go go:embed 與 portal 各一份）
	@python3 ./scripts/tools/dx/gen_tenant_id_json.py

.PHONY: tenant-id-json-check
tenant-id-json-check: ## 驗證兩份 committed tenant-id.json 與 schema 的 definitions.tenantId 同步（ADR-035 drift gate）
	@python3 ./scripts/tools/dx/gen_tenant_id_json.py --check

.PHONY: test-infra-table
test-infra-table: ## 從 tests/_*.py、tests/shared/_*.py 的模組 docstring 生成 test-map.md 的 helper 表（#4966）
	@python3 ./scripts/tools/dx/gen_test_infra_table.py

.PHONY: am-duration-json
am-duration-json: ## 從 tenant-config schema 的 definitions.duration 生成 portal 的 am-duration.json（#2711；committed artifact，比照 ADR-035）
	@python3 ./scripts/tools/dx/gen_am_duration_json.py

.PHONY: am-duration-json-check
am-duration-json-check: ## 驗證 committed am-duration.json 與 schema 的 definitions.duration 同步（#2711 drift gate）
	@python3 ./scripts/tools/dx/gen_am_duration_json.py --check

.PHONY: error-contract
error-contract: ## 從 tenant-api 的 internal/errcode 與錯誤種類表生成 portal 的 tenant-api-errors.json，並補 swagger ErrorResponse 的 Extra 欄位（#3202、#3272；committed artifact）
	@command -v go >/dev/null 2>&1 || { echo "ERROR: go is not on PATH; the contract is generated by components/tenant-api/cmd/gen-error-contract." >&2; exit 2; }
	@cd components/tenant-api && go run ./cmd/gen-error-contract

.PHONY: error-contract-check
error-contract-check: ## 驗證 committed tenant-api-errors.json 與 swagger ErrorResponse 的 Extra 欄位與 internal/errcode、錯誤種類表同步（#3202、#3272 drift gate）
	@command -v go >/dev/null 2>&1 || { echo "ERROR: go is not on PATH; the contract is checked by components/tenant-api/cmd/gen-error-contract." >&2; exit 2; }
	@cd components/tenant-api && go run ./cmd/gen-error-contract --check

.PHONY: lint-extract
lint-extract: ## 拆新 lint script（PR #154/#162/#166/#169/#170 共通 boilerplate codified）— 用法：make lint-extract NAME=foo_bar KIND=text DESCRIPTION="..." FILES='^docs/.*\.md$$' [DRY_RUN=1] [FORCE=1] [NO_HOOK=1]
	@if [ -z "$(NAME)" ] || [ -z "$(KIND)" ] || [ -z "$(DESCRIPTION)" ]; then \
		echo "Usage: make lint-extract NAME=<snake_case> KIND=<ast|text|yaml|meta|freshness> DESCRIPTION=\"<one-line>\" [FILES=<regex>]"; \
		echo ""; \
		echo "Examples:"; \
		echo "  make lint-extract NAME=foo_bar KIND=text DESCRIPTION=\"Detect foo_bar in docs\" FILES='^docs/.*\\.md$$'"; \
		echo "  make lint-extract NAME=baz KIND=ast DESCRIPTION=\"AST class\" FILES='^scripts/.*\\.py$$' DRY_RUN=1"; \
		echo "  make lint-extract NAME=qux KIND=meta DESCRIPTION=\"Cross-file consistency\" NO_HOOK=1  # don't auto-add hook entry"; \
		echo ""; \
		echo "Generates: scripts/tools/lint/check_<NAME>.py + tests/lint/test_check_<NAME>.py + .pre-commit-config.yaml hook entry"; \
		echo "Hook id: <NAME-with-hyphens>-check"; \
		echo "Per-line ignore marker per kind: text=<!-- name: ignore -->, ast/yaml/meta/freshness=# name: ignore"; \
		exit 1; \
	fi
	@python3 ./scripts/tools/dx/scaffold_lint.py \
		--name $(NAME) --kind $(KIND) --description "$(DESCRIPTION)" \
		$(if $(FILES),--files '$(FILES)') \
		$(if $(DRY_RUN),--dry-run) \
		$(if $(FORCE),--force) \
		$(if $(NO_HOOK),--no-hook)

# ⛔ 這條目標原本沒宣告 .PHONY（#1620 盲審量到）。少了它，repo root
# 只要出現一個名為 lint-docs 的檔案或目錄，make 就回 `'lint-docs' is up to date.`、
# rc 0，而 validate_all 一次都不跑——required check `Lint Documentation` 跑的正是這條。
# 實測：無 .PHONY + 同名檔 → rc 0；補上 .PHONY 的對照組 → rc 2。
.PHONY: lint-docs
lint-docs: $(DA_GUARD_PREREQ) $(DA_READ_PREREQ) ## 一站式文件 lint（versions + drift + tool consistency，支援 ARGS="--parallel"；platform_data 需要 da-guard：DA_GUARD_BINARY，未設就建 .build/da-guard；規則檔經 da-read：DA_READ_BINARY，未設就建 .build/da-read（DA_READ_PREREQ／DA_READ_ENV 已含 da-crdecode）；platform_data／byo_rulepack_table 經 da-crdecode：DA_CRDECODE_BINARY，未設就建 .build/da-crdecode）
	@$(DA_GUARD_ENV) $(DA_READ_ENV) python3 ./scripts/tools/validate_all.py \
		--only versions,tool_map,doc_map,rule_pack_stats,byo_rulepack_table,rule_packs,changelog,changelog_format,includes,platform_data,tool_consistency,alerts,cli_default_drift,cli_contract,frontmatter_versions,orphan_docs \
		$(ARGS)

.PHONY: lint-image-caveats
lint-image-caveats: ## 「已發布映像還是舊行為」註記的到期閘門：標記 <!-- image-caveat: vX.Y.Z --> 舊於 da-tools VERSION 即失敗（pre-tag 會跑）
	@python3 ./scripts/tools/lint/check_image_caveats.py

.PHONY: init-chart-pin-published
init-chart-pin-published: ## #1425 init 釘的 chart 版本必須就是樹裡的 chart：helm/threshold-exporter/ 在 exporter/v<pin> 之後有改動就失敗（pre-tag 會跑；release.yaml 的 tools/v* job 以 --require-tag 再跑）
	@python3 ./scripts/tools/lint/check_init_chart_pin_published.py

.PHONY: chart-image-flags
chart-image-flags: $(DA_CRDECODE_PREREQ) ## #4477 threshold-exporter chart 以預設值傳給 exporter 的每個旗標（例如 pathEncoded 的 -config-decode-dir），都要是它釘的映像（exporter/v<tag> 的原始碼；未打 tag 的本版看 HEAD）認得的（pre-tag 會跑；需 helm，以及讀渲染結果的 da-crdecode——沒設 DA_CRDECODE_BINARY 時自動建，需要 go）
	@$(DA_CRDECODE_ENV) python3 ./scripts/tools/lint/check_chart_image_flags.py

.PHONY: wizard-chart-pins-released
wizard-chart-pins-released: $(DA_GUARD_PREREQ) $(DA_READ_PREREQ) ## #2947 部署精靈釘的 chart 版本必須是樹裡的 chart 或已有 tag 的版本（pre-tag 會跑）；發版收尾用 `make platform-data RELEASE_CHARTS=1` 從 Chart.yaml 重寫
	@$(DA_GUARD_ENV) $(DA_READ_ENV) python3 ./scripts/tools/dx/generate_platform_data.py --check --release-charts

.PHONY: lint-egress
lint-egress: $(DA_CRDECODE_PREREQ) ## #566 T4 — log-aggregation 圖表 egress allowlist + env-override gate（需 helm；渲染結果經 da-crdecode 讀；ARGS="--values prod.yaml --allow-host siem.example.com"）
	@$(DA_CRDECODE_ENV) python3 ./scripts/tools/lint/check_log_egress_policy.py --ci $(ARGS)

.PHONY: adr-index adr-index-check
adr-index: ## 重新渲染 ADR 索引表（architecture-and-design.md + docs/adr/README{,.en}.md）與 mkdocs.yml 的 ADR nav 及英文標籤；新增/修改 ADR 後跑
	@python3 ./scripts/dx/generate_adr_index.py --write

adr-index-check: ## 驗證 ADR 索引表 freshness（pre-commit 已掛同等檢查）
	@python3 ./scripts/dx/generate_adr_index.py --check

.PHONY: planning-index planning-index-check
planning-index: ## 重新渲染 docs/internal/planning-index.md（修改任何 source frontmatter / flaky-tests / code annotation 後跑）
	@python3 ./scripts/dx/generate_planning_index.py --write

planning-index-check: ## 驗證 planning-index.md freshness（pre-commit 已掛同等檢查）
	@python3 ./scripts/dx/generate_planning_index.py --check

.PHONY: audit-rules
audit-rules: ## 季度 rule-corpus drift 稽核（dev-rules/hooks/skills/feedback；TRK-307，report → docs/internal/audit-reports/）
	@python3 ./scripts/ops/audit_rules_drift.py

.PHONY: lint-docs-mkdocs
lint-docs-mkdocs: ## mkdocs 嚴格 build 檢查（catch site-root vs filesystem path 歧義）— 動 docs/**.md push 前必跑
	@# Single source of truth：本 target + .github/workflows/docs-ci.yaml `Documentation Checks`
	@# 都呼叫 scripts/tools/lint/mkdocs_strict_check.sh。filter 邏輯只活在那一份 script。
	@# 為什麼必要：check_doc_links.py 用 filesystem 語意（`../../CHANGELOG.md` from
	@# `docs/internal/foo.md` 解析到 repo-root，OK），mkdocs 用 site-root 語意（`docs/`
	@# 是 root，jump 出去就 fail）。CI 已經卡，但要 push 後才知道；本 target 給本地 fast feedback。
	@# 依賴：pip install mkdocs-material mkdocs-static-i18n pymdown-extensions
	@bash scripts/tools/lint/mkdocs_strict_check.sh

.PHONY: lint-e2e
lint-e2e: ## Playwright 專用 lint（test.fixme/skip guard，A-13 enforcement）
	@# Single source of truth：本 target + `playwright-lint` pre-commit hook
	@# + .github/workflows/playwright.yml 的 "E2E Spec Lint (A-13)" job 都呼叫
	@# 同一支 script，指令本體只活在那一份（同 lint-docs-mkdocs 的作法）；
	@# 三者由 tests/lint/test_e2e_spec_lint.py 釘住，分岔會紅。
	@# 依賴缺席時 script 會 fail 並印出 `cd tests/e2e && npm ci`，不是靜默略過。
	@bash scripts/tools/lint/e2e_spec_lint.sh

.PHONY: lint-portal
lint-portal: ## da-portal 整套 lint：jsx-loader-compat / undefined-tokens / jsx-i18n / esbuild parse / line-count / registry-jsx parity / design-token ESLint ratchet
	@# Bundle of every lint that protects the docs/interactive/ tree.
	@# Each script exits 0 on success / 1 on findings. Run from repo
	@# root; designed for CI + local pre-tag verification.
	@echo "==> jsx-loader-compat"
	@python3 scripts/tools/lint/check_jsx_loader_compat.py
	@echo "==> undefined --da-* tokens"
	@PYTHONIOENCODING=utf-8 python3 scripts/tools/lint/check_undefined_tokens.py
	@echo "==> jsx i18n cross-check"
	@PYTHONIOENCODING=utf-8 python3 scripts/tools/lint/check_jsx_i18n.py
	@echo "==> portal jsx/js parse (the build's esbuild)"
	@PYTHONIOENCODING=utf-8 python3 scripts/tools/lint/lint_jsx_syntax.py --ci
	@echo "==> jsx line-count caps (strict)"
	@PYTHONIOENCODING=utf-8 python3 scripts/tools/lint/check_jsx_linecount.py --ci --strict
	@echo "==> tool-registry.yaml ↔ jsx parity"
	@python3 scripts/tools/lint/check_tool_registry_jsx_parity.py
	@echo "==> Hub UI badge drift (no hardcoded counts)"
	@python3 scripts/tools/lint/check_hub_badge_drift.py
	@echo "==> portal audience enum (closed vocab)"
	@python3 scripts/tools/lint/check_portal_audience_enum.py
	@echo "==> Hub registry entries (en/zh, icons, public role tasks)"
	@python3 scripts/tools/lint/check_hub_registry.py
	@echo "==> portal runtime assets shipped in da-portal image"
	@python3 scripts/tools/lint/check_portal_asset_shipping.py
	@echo "==> design-token ESLint ratchet (palette / hex / px / text token + suppressions diff)"
	@$(MAKE) --no-print-directory lint-portal-eslint
	@echo "==> dead-code ratchet (knip; dead-code-allowlist.json only shrinks)"
	@node tools/portal/scripts/dead-code-check.mjs

# #4292 / #4404 (ADR-013): raw Tailwind palette classes, hardcoded hex, hardcoded px in
# inline styles and the saturated error/warning token as text are ESLint rules
# (tools/portal/eslint-rules/, listed in ratchet-rules.json); the per-file, per-rule
# counts they tolerate are ESLint's bulk suppressions (tools/portal/eslint-suppressions.json)
# and may only go down.
# 同樣的兩步由 pre-commit 的 portal-eslint / eslint-suppressions-diff 執行（CI Lint job 逐條列出）。
.PHONY: lint-portal-eslint
lint-portal-eslint: portal-deps ## portal design-token ESLint ratchet：ESLint（新增或殘留 suppressions 都擋）＋ 每條規則的 suppressions 對 diff base 不得上升 ＋ 豁免指令與 baseline 一致
	@cd tools/portal && npx --no-install eslint .
	@python3 scripts/tools/lint/check_eslint_suppressions.py

# 遷掉違規、刪檔或改名後重寫 suppressions：先 prune（rc 1 代表還有未 suppress 的報告，
# 例如改名後的新路徑，交給下一步），再對 ratchet-rules.json 每條規則 --suppress-rule 補上。
# 新增的違規也會被這一步吸收，所以最後跑 diff 檢查：任一檔任一規則高於 diff base 即 rc 1。
# 同時重寫 eslint-directive-baseline.json：每個 `eslint-disable-next-line da/<規則> -- <理由>`
# 壓住的報告都記在裡面，新增的豁免與這份檔的那幾行在同一個 diff 裡審（#4887、ADR-013）。
# ESLint 寫出的檔沒有結尾換行，補上以免 file-hygiene 每次都改它。
.PHONY: eslint-suppressions
eslint-suppressions: portal-deps ## 重寫 tools/portal/eslint-suppressions.json（prune ＋ re-suppress）與豁免指令 baseline，再跑 diff 檢查
	@cd tools/portal && { npx --no-install eslint . --prune-suppressions >/dev/null; rc=$$?; [ $$rc -le 1 ] || exit $$rc; } \
		&& flags=$$(node -p "require('./eslint-rules/ratchet-rules.json').rules.map((r) => '--suppress-rule ' + r).join(' ')") \
		&& npx --no-install eslint . $$flags \
		&& node -e "const f='eslint-suppressions.json',fs=require('fs'),t=fs.readFileSync(f,'utf8');if(!t.endsWith('\\n'))fs.writeFileSync(f,t+'\\n')"
	@python3 scripts/tools/lint/check_eslint_suppressions.py --write-baseline
	@python3 scripts/tools/lint/check_eslint_suppressions.py

.PHONY: lint-new-script
lint-new-script: ## Run all CLI/SAST conventions on a single new lint script (PR-portal-6) — usage: make lint-new-script SCRIPT=scripts/tools/lint/check_foo.py
	@# All-in-one local pre-flight for newly-added lint scripts. Mirrors
	@# the CI-only gates that bit PR-portal-5 four times in a row
	@# (stderr routing / argparse / SAST / strict-linecount). Run this
	@# BEFORE the first git push to catch convention violations locally
	@# instead of in CI.
	@if [ -z "$(SCRIPT)" ]; then \
		echo "ERROR: SCRIPT variable required."; \
		echo "Usage: make lint-new-script SCRIPT=scripts/tools/lint/check_foo.py"; \
		exit 2; \
	fi
	@echo "==> Linting new script: $(SCRIPT)"
	@echo "==> [1/3] argparse + exit-code conventions"
	@python3 -m pytest tests/shared/test_tool_exit_codes.py -k "$$(basename $(SCRIPT))" -v --no-header
	@echo "==> [2/3] SAST conventions (encoding / shell=True / yaml-safe-load / stderr-routing / etc.)"
	@python3 -m pytest tests/shared/test_sast.py -k "$$(basename $(SCRIPT))" -v --no-header
	@echo "==> [3/3] tool-map registration check"
	@python3 scripts/tools/dx/generate_tool_map.py --check --lang all || \
		(echo "Hint: run 'python3 scripts/tools/dx/generate_tool_map.py --generate --lang all' to regenerate" && exit 1)
	@echo ""
	@echo "✓ All convention gates pass for $(SCRIPT)"

.PHONY: version-show
version-show: ## 顯示目前各版號線（含讀不到 SSOT 的線）
	@python3 ./scripts/tools/dx/bump_docs.py --show-current

.PHONY: bump-docs
bump-docs: ## 更新版號引用 (使用: make bump-docs PLATFORM=0.10.0 TOOLS=0.2.0 EXPORTER=0.6.0 PORTAL=2.8.0 TENANT_API=2.9.20)
	@python3 ./scripts/tools/dx/bump_docs.py \
		$(if $(PLATFORM),--platform $(PLATFORM)) \
		$(if $(EXPORTER),--exporter $(EXPORTER)) \
		$(if $(TOOLS),--tools $(TOOLS)) \
		$(if $(PORTAL),--portal $(PORTAL)) \
		$(if $(TENANT_API),--tenant-api $(TENANT_API))

# ----------------------------------------------------------
# Python 測試 & 覆蓋率
# ----------------------------------------------------------
.PHONY: test
test: ## 執行 Python 單元測試（pytest -n $(PYTEST_WORKERS) 平行；CI 同設定。debug → make test-serial）
	## Parallel (xdist) IS the default（ROI r6 D 波實測：host 全套 serial
	## vs -n auto 約 3.8x）。Matches CI's ci.yml (-n auto).
	## 含 `slow` 標記的測試：CI 的 Python Tests 以 -m "not slow" 跳過、改由
	## nightly-slow-tests.yaml 跑；本機這裡全跑（要跳過就 ARGS='-m "not slow"'）。
	## 判斷規則：單檔 / 單目錄小子集 serial 反而快——xdist 啟動 ~2s 蓋過
	## 收益，直接 `pytest tests/ops/` 或用 make test-serial。
	## Worker 數走 PYTEST_WORKERS（定義與理由見檔頭；預設 auto、不分平台）。
	@python3 -m pytest tests/ --ignore=tests/federation-e2e -n $(PYTEST_WORKERS) --tb=short $(ARGS)

.PHONY: test-serial
test-serial: ## pytest 循序版（pdb / 確定性順序 / 單檔小子集 debug 用）
	@python3 -m pytest tests/ --ignore=tests/federation-e2e -v --tb=short $(ARGS)

.PHONY: coverage
coverage: ## 測試覆蓋率報告 (使用: make coverage ARGS="--html" 產生 HTML)
	@python3 -m pytest tests/ --ignore=tests/federation-e2e -n $(PYTEST_WORKERS) \
		--cov --cov-report=term-missing \
		$(if $(findstring --html,$(ARGS)),--cov-report=html:.build/htmlcov) \
		--tb=short -q
	@$(if $(findstring --html,$(ARGS)),echo "✓ HTML 報告: .build/htmlcov/index.html")

.PHONY: test-e2e
# #3738：E2E 伺服的 docs/ 含 docs/assets/dist/，那是 build 產物、不在 git 裡，先從 source 建出來。
test-e2e: portal-build ## Portal E2E 煙霧測試 (Playwright, 需 Node.js 24，與 CI 同版；與 CI 一樣含 @visual)
	@cd tests/e2e && npm test -- $(ARGS)

.PHONY: test-e2e-visual
test-e2e-visual: portal-build ## 只跑 @visual (TRK-229)，比對 baseline png（CI 的 smoke job 也跑，含在 npm test）；baseline 走 Git LFS
	@cd tests/e2e && npm run test:visual -- $(ARGS)

.PHONY: test-e2e-visual-update
test-e2e-visual-update: portal-build ## ⛔ 重產 visual baseline。**只能在 Ubuntu** 跑（Windows host 字體渲染不同會產生 false positives）。建議用 GitHub Actions visual-baseline.yaml workflow_dispatch
	@if [ "$$(uname -s)" != "Linux" ]; then \
		echo "❌ Refuse to run on non-Linux host: '$$(uname -s)'"; \
		echo "   Use the 'Visual Regression Baseline Update' GitHub Actions workflow instead"; \
		echo "   ('Actions' tab → 'Visual Regression Baseline Update' → 'Run workflow')"; \
		exit 1; \
	fi
	@cd tests/e2e && npm run test:visual:update -- $(ARGS)

.PHONY: portal-build
portal-build: portal-deps ## Build portal ESM bundles (one per docs/assets/tool-registry.yaml tool)
	@cd tools/portal && npm run build

# #3738：serve-docs／test-e2e 等 target 依賴 portal-build，而全新 checkout 沒有
# tools/portal/node_modules（build 會死在找不到 esbuild）。node_modules 不存在、
# 或 package-lock.json 比上次安裝新（npm 安裝時寫 node_modules/.package-lock.json）
# 時才 `npm ci`；其他情況不重裝。
.PHONY: portal-deps
portal-deps: ## Install tools/portal npm deps when missing or older than package-lock.json
	@if [ ! -f tools/portal/node_modules/.package-lock.json ] || \
	    [ tools/portal/package-lock.json -nt tools/portal/node_modules/.package-lock.json ]; then \
		echo "==> tools/portal: npm ci"; \
		cd tools/portal && npm ci --no-audit --no-fund; \
	fi

# #3984：`git worktree add` 開的新樹沒有 tools/portal 與 tests/e2e 的 node_modules，
# 第一次 pr-preflight 必被 jsx-syntax-check 與 playwright-lint 擋。lockfile 與主
# checkout 相同時 hard link 主 checkout 的 node_modules（不下載、不佔空間），否則 npm ci。
.PHONY: worktree-deps
worktree-deps: ## Install tools/portal + tests/e2e npm deps in this tree (hard links from the main checkout when the lockfiles match)
	@bash scripts/ops/worktree_deps.sh

.PHONY: portal-build-watch
portal-build-watch: portal-deps ## Watch-mode portal build for dev iteration (TRK-230)
	@cd tools/portal && npm run build:watch

.PHONY: test-portal
test-portal: portal-deps ## Vitest unit tests for portal components (TRK-230; tests in tools/portal/tests/)
	@cd tools/portal && npm run test

.PHONY: portal-bundle-budget
portal-bundle-budget: portal-build ## Check portal dist bundle size budgets (TRK-232a; limits in check_portal_bundle_size.py)
	@python3 scripts/tools/lint/check_portal_bundle_size.py --ci

# ----------------------------------------------------------
# verify-diff — diff-scoped Python 測試選擇（測試 ROI 第六輪 W6-E）
# ----------------------------------------------------------
.PHONY: verify-diff
verify-diff: ## 由 diff 選跑 Python 測試（外部套件 Go/vitest/contract 只提示不代跑，未 ack 則 exit 1；BASE/ARGS 可調）
	@python3 scripts/tools/dx/verify_diff.py --base $(or $(BASE),origin/main) --run $(ARGS)

.PHONY: verify-diff-dry
verify-diff-dry: ## 只列 verify-diff 的 Python 測試選集與外部套件提示，不執行（BASE=origin/main 可調）
	@python3 scripts/tools/dx/verify_diff.py --base $(or $(BASE),origin/main) --dry-run $(ARGS)

.PHONY: verify-diff-check
verify-diff-check: ## test 檔可達性 lint：有 test 檔映射不到或解析失敗 → fail
	@python3 scripts/tools/dx/verify_diff.py --check

.PHONY: hook-profile
hook-profile: ## Pre-commit hook 逐一計時 profiling
	@echo "=== Pre-commit Hook Profile (--all-files) ==="
	@echo "Hook                              Time"
	@echo "--------------------------------  -------"
	@for hook in $$(grep '^\s*- id:' .pre-commit-config.yaml | sed 's/.*id: //' | tr -d ' '); do \
		START=$$(date +%s%N); \
		pre-commit run "$$hook" --all-files > /dev/null 2>&1; \
		END=$$(date +%s%N); \
		MS=$$(( (END - START) / 1000000 )); \
		printf "%-34s %5d ms\n" "$$hook" "$$MS"; \
	done
	@echo "--------------------------------  -------"
	@echo "(Tip: hooks with files: filter will be faster on real commits)"

# ----------------------------------------------------------
# Helm Chart 發佈
# ----------------------------------------------------------
CHART_DIR  := helm/threshold-exporter
CHART_VER  := $(shell grep '^version:' $(CHART_DIR)/Chart.yaml | awk '{print $$2}')

.PHONY: chart-package
chart-package: ## 打包 Helm chart (.tgz)
	@mkdir -p .build
	@helm package $(CHART_DIR) -d .build/
	@python3 -X utf8 scripts/tools/lint/check_chart_package_contents.py \
		--chart $(CHART_DIR) \
		--tgz .build/threshold-exporter-$(CHART_VER).tgz
	@echo "✓ .build/threshold-exporter-$(CHART_VER).tgz"

# chart 只由 release.yaml 發布：發布前 check_release_immutable.py 先比對
# registry 上的同版號（#3848）。本機推送的 `chart-push` 已移除——它沒有那道檢查，
# 可以讓同一版號對應兩份內容。

# ----------------------------------------------------------
# Release Tag（各線版號；清單見 release.yaml 的 on.push.tags）
# ----------------------------------------------------------
.PHONY: release-tag-exporter
release-tag-exporter: version-check ## 從 Chart.yaml 推導 exporter tag（觸發 image + Helm build）
	@echo "Chart.yaml version: $(CHART_VER)"
	@if git rev-parse "exporter/v$(CHART_VER)" >/dev/null 2>&1; then \
		echo "ERROR: tag exporter/v$(CHART_VER) already exists"; exit 1; \
	fi
	@git tag "exporter/v$(CHART_VER)"
	@echo "✅ Tag exporter/v$(CHART_VER) created locally."
	@echo "Run: git push origin exporter/v$(CHART_VER)"

# ----------------------------------------------------------
# da-portal Docker Image（Self-Hosted Interactive Tools）
# ----------------------------------------------------------
PORTAL_TAG ?= latest

.PHONY: portal-image
portal-image: ## Build da-portal Docker image
	@docker build -t $(OCI_REGISTRY)/da-portal:$(PORTAL_TAG) \
		-f components/da-portal/Dockerfile .
	@echo "✅ $(OCI_REGISTRY)/da-portal:$(PORTAL_TAG)"

.PHONY: portal-run
portal-run: ## 啟動 da-portal 容器（http://localhost:8080）
	@docker run --rm -p 8080:80 --name da-portal $(OCI_REGISTRY)/da-portal:$(PORTAL_TAG)

.PHONY: release-tag-portal
release-tag-portal: version-check ## 建立 portal tag（觸發 da-portal image build）
	@read -p "Portal version (e.g. 2.0.0): " ver; \
	if git rev-parse "portal/v$$ver" >/dev/null 2>&1; then \
		echo "ERROR: tag portal/v$$ver already exists"; exit 1; \
	fi; \
	git tag "portal/v$$ver"; \
	echo "✅ Tag portal/v$$ver created locally."; \
	echo "Run: git push origin portal/v$$ver"

# ----------------------------------------------------------
# 文件本地伺服
# ----------------------------------------------------------
.PHONY: serve-docs
# #3738：互動工具載入 docs/assets/dist/，先從 source 重建再伺服。
serve-docs: portal-build ## 啟動本地文件伺服器（含互動工具）
	@echo "Starting local docs server at http://localhost:8080"
	@echo "Interactive Tools Hub: http://localhost:8080/docs/interactive/"
	@echo "Press Ctrl+C to stop."
	@cd docs && python3 -m http.server 8080 --bind 127.0.0.1

# ----------------------------------------------------------
# try-local — onboarding showcase stack (#449 / #465)
# ----------------------------------------------------------
.PHONY: smoke-local
smoke-local: ## try-local：跑 smoke（驗 critical firing + /me 200 + 2 tenants + portal 200）
	@bash try-local/smoke.sh

.PHONY: chaos-tamper
chaos-tamper: ## try-local：💥 注入 tamper（聯邦撤銷 Act 2 headline 紅燈；~15s 生效）
	@bash try-local/chaos.sh tamper

.PHONY: chaos-heal
chaos-heal: ## try-local：✅ healed，聯邦撤銷儀表板恢復 calm-green
	@bash try-local/chaos.sh heal

.PHONY: clean-local
clean-local: ## try-local：完整清理 stack（down -v --remove-orphans，含匿名 volume）
	@docker compose -f try-local/docker-compose.yaml down -v --remove-orphans
	@rm -f try-local/seed/.demo-mode

.PHONY: help
help: ## 顯示說明
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-20s\033[0m %s\n", $$1, $$2}'
