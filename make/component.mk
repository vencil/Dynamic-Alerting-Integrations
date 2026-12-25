# ============================================================
# make/component.mk — Component 管理與 cluster 快捷操作
# ============================================================
# 由根 Makefile 依序 include（順序的理由見那裡）。⛔ 不要在這裡加會重建
# 任何 makefile 的規則（tests/ops/test_lib_makefile.py 的 unsafe_rules）。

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
component-deploy: ## Deploy threshold-exporter 到 kind（使用: make component-deploy COMP=threshold-exporter ENV=local）：組裝 CONFDIR（預設 dev 範例樹）成 ADR-207 切片與自訂告警規則、server-side apply，再 helm upgrade 帶 chart 的 values-local.yaml 與切片的 values.yaml
	@# ADR-207: the chart renders no ConfigMap; it mounts the assembler's
	@# shards. Same three steps as a customer's deploy (gitops-deployment.md
	@# section 3): assemble, apply the shards, install with their values.
	@if [ "$(COMP)" != "threshold-exporter" ]; then \
		echo "ERROR: component-deploy deploys COMP=threshold-exporter only (the one component with a chart and a values-local.yaml overlay)"; exit 2; \
	fi
	@if [ "$(ENV)" != "local" ]; then \
		echo "ERROR: component-deploy supports ENV=local only (helm/threshold-exporter/values-local.yaml)"; exit 2; \
	fi
	@ALLOW_SAMPLE_CONFDIR=1 bash scripts/ops/configmap_assemble.sh "$$CONFDIR" "$$CONFIGMAP_OUTDIR"
	@kubectl create namespace monitoring --dry-run=client -o yaml | kubectl apply -f -
	@kubectl apply --server-side -n monitoring -f "$$CONFIGMAP_OUTDIR/configmaps.yaml" -f "$$CONFIGMAP_OUTDIR/custom-alert-rules.yaml"
	@helm upgrade --install threshold-exporter helm/threshold-exporter \
		-n monitoring \
		-f helm/threshold-exporter/values-local.yaml \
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
