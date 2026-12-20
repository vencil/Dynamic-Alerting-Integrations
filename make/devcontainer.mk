# ============================================================
# make/devcontainer.mk — Dev Container 與在容器內跑的測試、tenant-api 文件／契約測試
# ============================================================
# 由根 Makefile 依序 include（順序的理由見那裡）。⛔ 不要在這裡加會重建
# 任何 makefile 的規則（tests/ops/test_lib_makefile.py 的 unsafe_rules）。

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
	@# Root 無 go.work——go test 必須逐 module 跑；module 清單由 git 追蹤的 go.mod
	@# 導出（例外與短名見 scripts/ops/dc_go_test.sh，#5021 PR-4）。用法：
	@#   make dc-go-test                          # 全部 module（--list 印出清單）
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
	@# defaults to 10 (CI-friendly); bump for local investigation. CI installs the
	@# same tests/contract/requirements.txt, whose versions come from
	@# requirements/ci-constraints.txt (#1158); pip no-ops when already satisfied.
	@bash scripts/ops/dx-run.sh bash -c '\
		set -o pipefail; \
		pip install -q -r tests/contract/requirements.txt 2>&1 | tail -3 || exit 1; \
		python3 tests/contract/run_contract_tests.py'

.PHONY: playbook-freshness
playbook-freshness: ## 檢查 Playbook 知識退火狀態（verified-at-version 是否跨版本過久）
	@python3 scripts/tools/lint/check_playbook_freshness.py
