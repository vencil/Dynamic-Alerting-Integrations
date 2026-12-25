# ============================================================
# make/lint.mk — lint 與文件工具（lint-docs、ADR／planning 索引、portal lint、版號引用）
# ============================================================
# 由根 Makefile 依序 include（順序的理由見那裡）。⛔ 不要在這裡加會重建
# 任何 makefile 的規則（tests/ops/test_lib_makefile.py 的 unsafe_rules）。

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
# rc 0，而 validate_all 一次都不跑——required check `Lint` 跑的正是這條（#5052 起由原本的 `Lint Documentation` 併入）。
# 實測：無 .PHONY + 同名檔 → rc 0；補上 .PHONY 的對照組 → rc 2。
.PHONY: lint-docs
lint-docs: $(DA_GUARD_PREREQ) $(DA_READ_PREREQ) ## 一站式文件 lint（versions + drift + tool consistency，支援 ARGS="--parallel"；platform_data 需要 da-guard：DA_GUARD_BINARY，未設就建 .build/da-guard；規則檔經 da-read：DA_READ_BINARY，未設就建 .build/da-read（DA_READ_PREREQ／DA_READ_ENV 已含 da-crdecode）；platform_data／byo_rulepack_table 經 da-crdecode：DA_CRDECODE_BINARY，未設就建 .build/da-crdecode）
	@$(DA_GUARD_ENV) $(DA_READ_ENV) python3 ./scripts/tools/validate_all.py \
		--only versions,tool_map,doc_map,rule_pack_stats,alert_coverage,byo_rulepack_table,rule_packs,changelog,changelog_format,includes,platform_data,tool_consistency,alerts,cli_default_drift,cli_contract,frontmatter_versions,orphan_docs \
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
adr-index: ## 重新渲染 ADR 索引表（architecture-and-design.md + docs/adr/README{,.en}.md）、README 的閱讀主線與 mkdocs.yml 的 ADR nav 及英文標籤；新增/修改 ADR 或改 docs/adr/topics.yaml 的 reading 後跑
	@python3 ./scripts/tools/dx/generate_adr_index.py --write

adr-index-check: ## 驗證 ADR 索引表 freshness（pre-commit 已掛同等檢查）
	@pre-commit run adr-index-check --all-files

# A make variable as one single-quoted shell word, read without expansion:
# a title may hold `'`, `$` or backticks.
shell_word = '$(subst ','\'',$(value $(1)))'

.PHONY: adr-new adr-move adr-rename-section
adr-new: ## 開新 ADR：取主題的下一個編號（docs/adr/topics.yaml），寫中英骨架，重產 ADR 索引、planning index 與 doc-map：TOPIC=<主題 id> TITLE="<英文標題>" [TITLE_ZH="<中文標題>"] [DRY_RUN=1]
	@test -n $(call shell_word,TOPIC) -a -n $(call shell_word,TITLE) || { echo 'usage: make adr-new TOPIC=<id> TITLE="<English title>" [TITLE_ZH="<中文標題>"] [DRY_RUN=1]' >&2; exit 2; }
	@python3 ./scripts/tools/dx/adr_refs.py new $(call shell_word,TOPIC) $(call shell_word,TITLE) \
		$(if $(value TITLE_ZH),--title-zh $(call shell_word,TITLE_ZH)) $(if $(DRY_RUN),--dry-run)
	@$(if $(DRY_RUN),true,python3 ./scripts/tools/dx/generate_adr_index.py --write \
		&& python3 ./scripts/tools/dx/generate_planning_index.py --write \
		&& python3 ./scripts/tools/dx/generate_doc_map.py --generate --lang all)

adr-move: ## 把 ADR 的所有引用改指向另一份（合併、退役、重編號）：FROM=ADR-a TO=ADR-b [SECTION_MAP='舊=新 …'] [DRY_RUN=1]；TO 不存在時改檔名，存在時刪除 FROM 的檔案
	@test -n "$(FROM)" -a -n "$(TO)" || { echo "usage: make adr-move FROM=ADR-a TO=ADR-b [SECTION_MAP='OLD=NEW ...'] [DRY_RUN=1]" >&2; exit 2; }
	@python3 ./scripts/tools/dx/adr_refs.py move $(FROM) $(TO) \
		$(foreach m,$(SECTION_MAP),--section-map '$(m)') $(if $(DRY_RUN),--dry-run)

adr-rename-section: ## 改 ADR 一個小節的標題並改寫所有 ADR-n §舊 引用、連結錨點與 adr-check 標記：ADR=ADR-n OLD=舊 NEW=新 [DRY_RUN=1]
	@test -n "$(ADR)" -a -n "$(OLD)" -a -n "$(NEW)" || { echo "usage: make adr-rename-section ADR=ADR-n OLD=<section> NEW=<section> [DRY_RUN=1]" >&2; exit 2; }
	@python3 ./scripts/tools/dx/adr_refs.py rename-section $(ADR) '$(OLD)' '$(NEW)' $(if $(DRY_RUN),--dry-run)

.PHONY: planning-index planning-index-check
planning-index: ## 重新渲染 docs/internal/planning-index.md（修改任何 source frontmatter / flaky-tests / code annotation 後跑）
	@python3 ./scripts/tools/dx/generate_planning_index.py --write

planning-index-check: ## 驗證 planning-index.md freshness（pre-commit 已掛同等檢查）
	@pre-commit run planning-index-check --all-files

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
	@# 依賴：pip install -r requirements/sets/docs.txt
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
	@python3 scripts/tools/lint/check_undefined_tokens.py
	@echo "==> jsx i18n cross-check"
	@python3 scripts/tools/lint/check_jsx_i18n.py
	@echo "==> portal jsx/js parse (the build's esbuild)"
	@python3 scripts/tools/lint/lint_jsx_syntax.py --ci
	@echo "==> jsx line-count caps (strict)"
	@python3 scripts/tools/lint/check_jsx_linecount.py --ci --strict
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

# #4292 / #4404 (ADR-500): raw Tailwind palette classes, hardcoded hex, hardcoded px in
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
# 壓住的報告都記在裡面，新增的豁免與這份檔的那幾行在同一個 diff 裡審（#4887、ADR-500）。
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
