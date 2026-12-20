# ============================================================
# make/verify-diff.mk — verify-diff 與 pre-commit hook profiling
# ============================================================
# 由根 Makefile 依序 include（順序的理由見那裡）。⛔ 不要在這裡加會重建
# 任何 makefile 的規則（tests/ops/test_lib_makefile.py 的 unsafe_rules）。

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
	@pre-commit run verify-diff-check --all-files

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
