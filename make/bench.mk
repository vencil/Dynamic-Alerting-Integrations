# ============================================================
# make/bench.mk — 驗證、效能基準、soak 與展演
# ============================================================
# 由根 Makefile 依序 include（順序的理由見那裡）。⛔ 不要在這裡加會重建
# 任何 makefile 的規則（tests/ops/test_lib_makefile.py 的 unsafe_rules）。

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

# 需要 prometheus（PATH 上或 PROMETHEUS_BINARY）與 promtool；不需要叢集。
# 只在本機量測時建 exporter，CI 不建它，所以不寫 $(GO_BUILD)（那會要求 CI 快取它）。
.PHONY: bench-rule-scale
bench-rule-scale: $(DA_READ_PREREQ) ## 實測規則評估成本隨租戶數的變化，記錄結果並重生 docs/benchmarks 的表格（一小時以上，期間別跑別的工作）
	@sh scripts/ops/go_build.sh components/threshold-exporter/app . $(CURDIR)/.build/threshold-exporter
	@$(DA_READ_ENV) python3 scripts/ops/bench_rule_scale.py record \
		--prometheus "$${PROMETHEUS_BINARY:-prometheus}" --exporter .build/threshold-exporter $(ARGS)

.PHONY: bench-latency-docs
bench-latency-docs: ## 由已記錄的 CI 結果重生 docs/benchmarks 的載入與端到端表格；換數字用 ARGS="record --nightly … --e2e …"（見 benchmark-playbook）
	@python3 scripts/ops/bench_latency.py $(or $(ARGS),render)

.PHONY: go-bench
go-bench: ## Go micro-benchmark (-count=5, 含 1000T incremental reload，需 ~3min)
	cd components/threshold-exporter/app && go test -bench=. -benchmem -count=5 -run="^$$" -timeout=15m ./...

.PHONY: go-bench-clean
go-bench-clean: ## Go micro-benchmark via bench_wrapper (stdout-clean, -json filtered; Planning A-15)
	@cd components/threshold-exporter/app && \
		BENCH_OUT_DIR="$${BENCH_OUT_DIR:-$${PWD}/_out}" \
		bash $(CURDIR)/scripts/bench/bench_wrapper.sh \
		-bench=. -benchmem -count=$${COUNT:-5} -run="^$$" -timeout=15m ./...

.PHONY: bench-interleave
bench-interleave: ## bench_interleave.sh 本機 smoke（base==pr、ROUNDS=2、短 benchtime）— 驗 interleave+canary+benchstat 機制，不需 GH Actions
	@mkdir -p .build/bench-interleave
	@command -v benchstat >/dev/null 2>&1 || { echo "[bench-interleave] benchstat 未安裝 → go install golang.org/x/perf/cmd/benchstat@latest"; exit 2; }
	@BASE_DIR="$(CURDIR)/components/threshold-exporter/app" \
		PR_DIR="$(CURDIR)/components/threshold-exporter/app" \
		CANARY_DIR="$(CURDIR)/scripts/bench/bench-canary" \
		BENCH_OUT_DIR="$(CURDIR)/.build/bench-interleave" \
		ROUNDS="$${ROUNDS:-2}" BENCHTIME="$${BENCHTIME:-1s}" CANARY_BENCHTIME="$${CANARY_BENCHTIME:-1s}" \
		BENCH_RE="$${BENCH_RE:-_1000(_|$$)|Simulate_DeepChain}" \
		bash $(CURDIR)/scripts/bench/bench_interleave.sh
	@echo "[bench-interleave] benchstat base vs pr（base==pr → 應 ~無差；canary 兩條應出現）:"
	@benchstat -filter '.unit:(sec/op OR B/op OR allocs/op)' \
		.build/bench-interleave/bench-base.txt .build/bench-interleave/bench-pr.txt || true

.PHONY: benchmark-report
benchmark-report: ## 1000-scale baseline（flat、hierarchical、mixed-mode、churn 與 pkg/config library 各組） → .build/bench-baseline.txt（release-baseline source for release-attach-bench-baseline.yaml；起於 #60 Phase 1 informational pilot，Phase 2 gate 已轉 #435/#458；COUNT/BENCHTIME 可覆寫）
	@mkdir -p .build
	@echo "[benchmark-report] running 1000-scale baseline (count=$${COUNT:-6}, benchtime=$${BENCHTIME:-3s}; samples 2..N treated as steady-state by Phase 2 median-of-5)"
	@cd components/threshold-exporter/app && \
		BENCH_OUT_DIR="$(CURDIR)/.build" \
		bash $(CURDIR)/scripts/bench/bench_wrapper.sh \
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
soak-readiness: $(DA_GUARD_PREREQ) ## v2.8.0 readiness chaos soak (4hr default; ARGS="--duration-min 240 --reload-interval-sec 60 --metrics-poll-sec 30"). 需先啟動 threshold-exporter 並指向 conf.d；需要 da-guard：DA_GUARD_BINARY，未設就建 .build/da-guard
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
bench-e2e: $(DA_GUARD_PREREQ) ## B-1 Phase 2 e2e harness — local-only (5-8 min wall-clock). COUNT=N runs (default 30), E2E_FIXTURE_KIND=synthetic-v1|synthetic-v2|customer-anon (default synthetic-v2). The synthetic fixture generator needs da-guard (DA_GUARD_BINARY; unset builds .build/da-guard).
	@$(DA_GUARD_ENV) bash ./scripts/ops/bench_e2e_run.sh

.PHONY: bench-e2e-aggregate
bench-e2e-aggregate: ## Aggregate existing per-run-*.json under tests/e2e-bench/bench-results/ without re-running the stack. ARGS=--baseline-glob '...' --gate-threshold-pct 30
	@cd tests/e2e-bench && python3 aggregate.py $(ARGS)

.PHONY: perf-datools-baseline
perf-datools-baseline: $(DA_GUARD_PREREQ) ## da-tools 容量基線（預設 2500 租戶）：batch-diagnose／threshold-recommend／offboard／drift-detect／config-history snapshot 對 stub Prometheus 與假 kubectl 的 HTTP 請求數、子行程數、開檔數（決定性）＋牆鐘時間（參考）。ARGS=--tenants N --json FILE；需要 da-guard（DA_GUARD_BINARY，未設就建 .build/da-guard）。不在預設測試裡。
	@$(DA_GUARD_ENV) python3 tests/perf/datools_capacity_baseline.py $(ARGS)

.PHONY: federation-e2e
federation-e2e: ## ADR-404 (#516) federation request-path E2E — docker-compose gateway/proxy/storage, renders the real chart config, runs the pytest scenarios. NOT part of `make test`.
	@bash ./scripts/ops/federation_e2e_run.sh

.PHONY: test-alert
test-alert: ## 硬體故障/服務中斷測試 — Kill process 模擬 Hard Outage (使用: make test-alert TENANT=db-b)
	@./scripts/test-alert.sh $(TENANT)
