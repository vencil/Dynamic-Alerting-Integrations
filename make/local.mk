# ============================================================
# make/local.mk — 本機伺服：文件與 try-local stack
# ============================================================
# 由根 Makefile 依序 include（順序的理由見那裡）。⛔ 不要在這裡加會重建
# 任何 makefile 的規則（tests/ops/test_lib_makefile.py 的 unsafe_rules）。

# ----------------------------------------------------------
# 文件本地伺服
# ----------------------------------------------------------
.PHONY: serve-docs
# #3738：互動工具載入 docs/assets/dist/，先從 source 重建再伺服。
serve-docs: portal-build ## 啟動本地文件伺服器（含互動工具）
	@echo "Starting local docs server at http://localhost:8080"
	@echo "Interactive Tools Hub: http://localhost:8080/interactive/"
	@echo "Press Ctrl+C to stop."
	@cd docs && python3 -m http.server 8080 --bind 127.0.0.1

# ----------------------------------------------------------
# try-local — onboarding showcase stack (#449 / #465)
# ----------------------------------------------------------
.PHONY: smoke-local
smoke-local: ## try-local：跑 smoke（驗 critical firing + /me 200 + 2 tenants + portal 200）
	@bash try-local/smoke.sh

.PHONY: chaos-tamper
chaos-tamper: ## try-local：💥 注入 tamper（聯邦撤銷 Act 2 headline 紅燈；約 1 分鐘後重新整理儀表板）
	@bash try-local/chaos.sh tamper

.PHONY: chaos-heal
chaos-heal: ## try-local：✅ healed，聯邦撤銷儀表板恢復 calm-green
	@bash try-local/chaos.sh heal

.PHONY: clean-local
clean-local: ## try-local：完整清理 stack（down -v --remove-orphans，含匿名 volume）
	@docker compose -f try-local/docker-compose.yaml down -v --remove-orphans
	@rm -f try-local/seed/.demo-mode
