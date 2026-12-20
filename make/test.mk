# ============================================================
# make/test.mk — Python 測試與覆蓋率
# ============================================================
# 由根 Makefile 依序 include（順序的理由見那裡）。⛔ 不要在這裡加會重建
# 任何 makefile 的規則（tests/ops/test_lib_makefile.py 的 unsafe_rules）。
#
# PYTEST_WORKERS／PYTEST_IGNORE 定義在根 Makefile 的檔頭（recipe 註解裡的
# 「檔頭」指那裡）。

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
	@python3 -m pytest tests/ $(PYTEST_IGNORE) -n $(PYTEST_WORKERS) $(ARGS)

.PHONY: test-serial
test-serial: ## pytest 循序版（pdb / 確定性順序 / 單檔小子集 debug 用）
	@python3 -m pytest tests/ $(PYTEST_IGNORE) -v $(ARGS)

.PHONY: coverage
coverage: ## 測試覆蓋率報告 (使用: make coverage ARGS="--html" 產生 HTML)
	@python3 -m pytest tests/ $(PYTEST_IGNORE) -n $(PYTEST_WORKERS) \
		--cov --cov-report=term-missing \
		$(if $(findstring --html,$(ARGS)),--cov-report=html:.build/htmlcov) \
		-q
	@$(if $(findstring --html,$(ARGS)),echo "✓ HTML 報告: .build/htmlcov/index.html")
