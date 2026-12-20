# ============================================================
# make/load.mk — port-forward 與負載注入
# ============================================================
# 由根 Makefile 依序 include（順序的理由見那裡）。⛔ 不要在這裡加會重建
# 任何 makefile 的規則（tests/ops/test_lib_makefile.py 的 unsafe_rules）。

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
