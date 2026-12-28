# ============================================================
# make/versions.mk — 計數一致性、CI 依賴鎖檔
# ============================================================
# 由根 Makefile 依序 include（順序的理由見那裡）。⛔ 不要在這裡加會重建
# 任何 makefile 的規則（tests/ops/test_lib_makefile.py 的 unsafe_rules）。

# 版號不在這裡管：原始碼只寫佔位版號，發布時由 stamp_release.py 蓋上（ADR-504）。
# 計數規則自己失效（來源讀不到 NO-SOURCE、檔案不在 MISSING、句型變了 DEAD）也會失敗。
.PHONY: version-check
version-check: $(DA_READ_PREREQ) ## 檢查文件裡的計數與來源一致（需要 da-read：DA_READ_BINARY，未設就建 .build/da-read）
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/sync_counts.py --check

# #3857：直接跑 sync_counts.py 在沒有 .build/、也沒設 DA_READ_BINARY 的乾淨樹上會以
# exit 2 失敗（da-read was not found），所以兩個目標都掛 $(DA_READ_PREREQ)。
.PHONY: sync-counts
sync-counts: $(DA_READ_PREREQ) ## 把 README 等處的計數寫回與來源一致（只檢查用 make version-check；需要 da-read：DA_READ_BINARY，未設就建 .build/da-read）
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/sync_counts.py

# #5011：requirements/ci-constraints.txt 是 requirements/ci.in 經 uv 編出的鎖檔，
# 不手改。編譯指令、Python 版本與平台的取法都在 scripts/ops/ci_lock.sh（pre-commit
# hook 也呼叫它），這裡只是入口。
.PHONY: ci-lock
ci-lock: ## 由 requirements/ci.in 重編 requirements/ci-constraints.txt（uv；升遞移依賴：UPGRADE=<套件>）
	@bash scripts/ops/ci_lock.sh $(if $(UPGRADE),--upgrade-package $(UPGRADE))

.PHONY: ci-lock-check
ci-lock-check: ## 檢查 requirements/ci-constraints.txt 正是 ci.in 的編譯結果（需連 PyPI；make 對兩種失敗都回 2，要分辨看訊息或直接跑 bash scripts/ops/ci_lock.sh --check：rc 1＝不一致，rc 2＝沒比成）
	@pre-commit run ci-lock-check --all-files
