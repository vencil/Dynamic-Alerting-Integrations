# ============================================================
# make/portal.mk — da-portal 建置與 Playwright E2E
# ============================================================
# 由根 Makefile 依序 include（順序的理由見那裡）。⛔ 不要在這裡加會重建
# 任何 makefile 的規則（tests/ops/test_lib_makefile.py 的 unsafe_rules）。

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
