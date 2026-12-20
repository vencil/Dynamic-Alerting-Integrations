# ============================================================
# make/pre-tag.mk — pre-tag 品質閘門（打 tag 前）
# ============================================================
# 由根 Makefile 依序 include（順序的理由見那裡）。⛔ 不要在這裡加會重建
# 任何 makefile 的規則（tests/ops/test_lib_makefile.py 的 unsafe_rules）。

.PHONY: pre-tag
pre-tag: version-check lint-docs lint-image-caveats init-chart-pin-published chart-image-flags wizard-chart-pins-released playbook-freshness-ll changelog-fragments-consumed changelog-release-date draft-advisory-check advisory-patched-check benchmark-report-warn docker-build-all trivy-scan-all ## ⛔ Pre-tag 品質閘門（所有檢查必須通過才能打 tag；benchmark-report + trivy informational）
	@echo ""
	@echo "============================================================"
	@echo "  Pre-tag Gate: version-check ✅  lint-docs ✅  image-caveats ✅  init-chart-pin ✅  chart-image-flags ✅  wizard-chart-pins ✅  playbook-freshness (advisory — read its output above; it never blocks)"
	@echo "  Changelog fragments assembled ✅  Changelog release date (advisory — read its output above)  Draft-advisory check ✅  Advisory patched versions ✅  Docker build (8 self-built images) ✅  Trivy CVE scan (informational)"
	@echo "  Bench baseline: .build/bench-baseline.txt (informational, issue #60 Phase 1)"
	@echo "  Safe to create tags."
	@echo "============================================================"

# --- #2102: every changelog.d/ fragment must be assembled before tagging ---
# The release wrap-up turns changelog.d/ into ## [vX.Y.Z] and deletes the
# fragments. One left on the tagged commit either missed these notes or gets
# assembled again next release; nothing else notices either way.
.PHONY: changelog-fragments-consumed
changelog-fragments-consumed: ## ⛔ 擋住「changelog.d/ 還有沒組裝的片段就打 tag」（#2102）
	@python3 scripts/tools/dx/generate_changelog.py --check-consumed

# --- #4396: the new heading's date is checked against its tag's commit ---
# changelog-tag-parity holds every `## [vX.Y.Z] ... (date)` to the UTC date of
# the commit its tag points to. The wrap-up PR writes that date before the tag
# exists, so it is a guess; --pre-tag prints a ⚠️ when the newest, untagged
# heading is not dated like HEAD (the commit a tag pushed now lands on).
# The date advice itself never blocks (no --ci, so findings exit 0): a wrong
# date is fixed by a PR after the tag, and the gate enforces it on the next
# change to a CHANGELOG file. ⚠️ It still exits 2, and stops pre-tag, when it
# cannot judge at all: no final v* tag, an unreadable tag commit, a shallow
# clone missing tags, or no resolvable diff base — fetch the tags and rerun.
.PHONY: changelog-release-date
changelog-release-date: ## 提示新版段落日期與 HEAD commit 的 UTC 日期不符（advisory；#4396）
	@python3 scripts/tools/lint/check_changelog_tag_parity.py --pre-tag

# --- #1269 / TRK-354: unpublished draft security advisory gate ---
# WHY THIS IS A MAKE TARGET AND NOT ONLY A CHECKLIST LINE: a draft advisory
# appears in NO list a maintainer routinely scans — not issues, not PRs — and
# GitHub has no expiry or staleness reminder for it. So "we'll publish it with
# the next release" is a decision that nothing will ever wake you up about.
# The one event guaranteed to happen is the release itself, which is why the
# check hangs off pre-tag. `vibe-release` Rule 4 already described this, but a
# skill only fires when an agent invokes it — a human running `make pre-tag`
# got no check at all. Codified beats documented (#1295 fold-in).
#
# FAIL-CLOSED, deliberately, in BOTH directions:
#   * drafts exist        -> abort, print them, make the maintainer decide
#   * gh missing / query fails -> abort too. A release that silently skipped
#     this check is precisely the failure mode above; "couldn't ask" must not
#     read as "nothing to publish".
# Escape hatch is explicit and recorded in the shell history, mirroring the
# `acknowledgeDataMove` precedent: ADVISORY_ACK=1 make pre-tag
#
# ⛔ `--paginate` IS LOAD-BEARING, not tidiness. `gh api` returns one page
# (30) by default, so without it a repo with more advisories than that would
# have its later drafts silently omitted and this gate would report "none" —
# a fail-OPEN, in the one direction every other branch here is careful to
# avoid. (Verified: --paginate composes with --jq, applying the filter per
# page and concatenating.)
#
# ⚠️ HONEST BOUNDARY — this covers the LOCAL path only. `release.yaml`
# triggers on tag push, and nothing mechanically requires `make pre-tag` to
# have run first, so `git push origin <tag>` still reaches the release
# workflow without ever consulting this check. That is a strictly smaller
# hole than before (the check previously existed only as a skill instruction
# that fired when an agent invoked it), but it is NOT full enforcement: for
# that the same query has to run inside release.yaml ahead of any build/push
# step, which changes release semantics (a tag would then be able to exist
# with no release behind it) and needs its own decision on what the CI-side
# equivalent of ADVISORY_ACK should be. Raised by review on #1324; not folded
# in here because it is a change to the release path, not to this gate.
.PHONY: draft-advisory-check
draft-advisory-check: ## ⛔ 擋住「有未發布 draft advisory 就打 tag」（#1269；ADVISORY_ACK=1 可明示略過）
	@# ⛔ ONE shell for the whole recipe. Each `@` line in a Makefile is its own
	@# shell, so an `exit 0` on an early line aborts only THAT shell and make
	@# happily runs the next one — the first version of this gate had the ack
	@# branch on its own line and ADVISORY_ACK=1 did nothing (caught by running
	@# it, not by reading it).
	@if [ "$$ADVISORY_ACK" = "1" ]; then \
		echo "⚠️  draft-advisory-check: 由 ADVISORY_ACK=1 明示略過"; \
	elif ! command -v gh >/dev/null 2>&1; then \
		echo "❌ draft-advisory-check: 找不到 gh CLI，無法查詢 draft advisory。"; \
		echo "   這一項刻意 fail-closed：查不到 ≠ 沒有。裝 gh 或 ADVISORY_ACK=1 明示略過。"; \
		exit 1; \
	elif ! drafts=$$(gh api --paginate repos/{owner}/{repo}/security-advisories \
			--jq '.[] | select(.state=="draft") | .ghsa_id + " | " + .summary' 2>/dev/null); then \
		echo "❌ draft-advisory-check: gh api 查詢失敗（權限不足或網路問題）。"; \
		echo "   需要能讀 security advisories 的 token；或 ADVISORY_ACK=1 明示略過。"; \
		exit 1; \
	elif [ -n "$$drafts" ]; then \
		echo "❌ draft-advisory-check: 有未發布的 draft advisory —"; \
		echo "$$drafts" | sed 's/^/     /'; \
		echo "   對照它的觸發條件決定是否隨這次 release 發布（通常還要回填 patched_versions）。"; \
		echo "   決定「這次不發」也可以，但要是一個決定：ADVISORY_ACK=1 make pre-tag"; \
		exit 1; \
	else \
		echo "✅ draft-advisory-check: 無未發布 draft advisory"; \
	fi

# --- #1269: every advisory row's patched_versions must exist in its version space ---
# GitHub validates neither version field for ecosystem `other`, so a row can
# name a version that was never published, or stay empty after the fix
# shipped. Runs WITHOUT regard to ADVISORY_ACK: that acknowledges "drafts are
# not published now", not "their rows may be wrong". Fail-closed both ways
# (rc 2 when it cannot ask). ⚠️ It cannot fail the release that CREATES the
# fixed version (not published yet at pre-tag); a forgotten fill fails the
# next pre-tag. Needs gh, network to ghcr.io, and a non-shallow clone for
# git-only chart rows.
.PHONY: advisory-patched-check
advisory-patched-check: ## ⛔ 擋住「advisory 的 patched 版號不存在，或修正版已發布卻沒回填」（#1269）
	@python3 scripts/tools/dx/check_advisory_patched_versions.py

# --- #474 Layer 2: local pre-tag Docker build + Trivy gate ---
# release.yaml builds 5 of these 7 images at tag push; building them locally in
# pre-tag catches #472/#473-class build breaks BEFORE the tag, not after.
# ⚠️ federation-audit-sidecar ships INSIDE a Helm chart and is never published,
# so release.yaml never builds it at all (#1337); it is built here, by
# component-docker-build.yaml and by the nightly scan.
# (Until #1278 D1 federation-audit-sidecar also compiled mtail and was rebuilt
# by the federation-e2e compose stack; it is Alpine + logrotate now.) pre-tag already reaches the network for
# recipe-preview's promtool tarball and tenant-api's `go mod download`, so this
# is not a new class of failure — just a slower step.
# Needs docker (buildx) + trivy on PATH — run on the maintainer machine /
# dev container, not a bare host. docker-build-all is a HARD gate (build
# failure aborts pre-tag); trivy-scan-all is informational (prints CVEs but
# does not block — same stance as Layer 1 / #448).
# ⛔ The image list here is pinned against nightly-image-scan.yaml,
# component-docker-build.yaml and the Dockerfile inventory by
# test_selfbuilt_matrix_covers_every_dockerfile (#1337) — adding a build here
# without adding it there (or vice versa) is a hard test failure, by design.
.PHONY: docker-build-all trivy-scan-all
docker-build-all: ## 建 7 個 self-built image（local --load，無 push；#474 Layer 2）
	@docker buildx build --load -t local-test:threshold-exporter -f components/threshold-exporter/app/Dockerfile .
	@docker buildx build --load -t local-test:da-portal -f components/da-portal/Dockerfile .
	@docker buildx build --load -t local-test:tenant-api -f components/tenant-api/Dockerfile .
	@# recipe-preview：context=repo root；multi-arch Dockerfile 用 buildx 注入的 TARGETARCH
	@# 選對應 promtool tarball + per-arch SHA（單平台 --load 即 host arch）。
	@docker buildx build --load -t local-test:recipe-preview -f components/recipe-preview/Dockerfile .
	@# da-tools：stub build.sh-assembled tools/ + 預編 Go binary（COPY-path smoke，不編 Go；
	@# Dockerfile 只 COPY+chmod 不執行 binary，故 stub 可驗 COPY 路徑 / 語法）。
	@# #463 multi-arch：Dockerfile 改 COPY 帶 arch 後綴（da-guard.<arch>），stub 須對應。
	@# 哪幾顆 binary 只有一份清單：components/da-tools/app/go-binaries.txt。
	@mkdir -p components/da-tools/app/tools
	@bins="$$(sh scripts/ops/da_tools_go_binaries.sh)" && for b in $$bins; do for a in amd64 arm64; do touch "components/da-tools/app/$$b.$$a"; done; done
	@docker buildx build --load -t local-test:da-tools components/da-tools/app
	@# 隨 chart 出貨、從不發布的自建 image（#1337）——build context 就是它自己的目錄。
	@docker buildx build --load -t local-test:federation-audit-sidecar helm/federation-gateway/audit-sidecar
	@# try-local 的產生器服務 runtime（#2903）：只給 demo compose 用、從不發布。
	@# build context 是 repo root：da-guard stage 從 exporter 的 Go 建置（#3530）。
	@docker buildx build --load -t local-test:try-local-generator -f try-local/generator/Dockerfile .

# Trivy 版本釘：與 .github/workflows/** 每個 trivy-action 的 `version:`、
# .devcontainer/install-trivy.sh 同版（tests/shared/test_toolchain_pin_parity.py）。
# 本地與 CI 的 trivy 不同版，偵測邏輯就不同，pre-tag 看到的 CVE 清單對不上 CI——
# 所以版本不符時明講，不靜默用 PATH 上剛好有的那支。
TRIVY_VERSION := 0.74.0

trivy-scan-all: docker-build-all ## Trivy CVE scan 7 個 image（informational：印出但不擋，#448）
	@# informational 指的是「CVE finding 不擋」（--exit-code 0）；trivy 沒裝、或掃描本身
	@# 失敗（映像不在、DB 抓不到）都是沒掃到，不是沒 finding，要非零退出（#5021 B6）。
	@if ! command -v trivy >/dev/null 2>&1; then \
	  echo "❌ 沒有 trivy：什麼都沒掃（bash .devcontainer/install-trivy.sh 裝 CI 同版 $(TRIVY_VERSION)）"; \
	  exit 1; \
	fi; \
	have=$$(trivy --version 2>/dev/null | awk '/^Version:/ && v == "" {v = $$2} END {print v}'); \
	if [ "$$have" != "$(TRIVY_VERSION)" ]; then \
	  echo "⚠️  本地 trivy $${have:-<讀不到版號>} ≠ CI 釘的 $(TRIVY_VERSION)：CVE 結果可能與 CI 不同（bash .devcontainer/install-trivy.sh 裝同版）"; \
	fi
	@rc=0; \
	for img in threshold-exporter da-portal tenant-api da-tools recipe-preview federation-audit-sidecar try-local-generator; do \
	  echo "[trivy] local-test:$$img"; \
	  trivy image --severity HIGH,CRITICAL --ignore-unfixed --exit-code 0 local-test:$$img || { echo "❌ local-test:$$img 掃描失敗"; rc=1; }; \
	done; \
	exit $$rc

.PHONY: playbook-freshness-ll
playbook-freshness-ll: ## 檢查 Playbook + LL 條目知識退火狀態（pre-tag 時自動執行）
	@python3 scripts/tools/lint/check_playbook_freshness.py --scan-ll

.PHONY: verify-release
verify-release: ## 驗證 tools/v* release artefact (sha256 + cosign keyless). 用：make verify-release TAG=tools/v2.8.0 ARTEFACT=da-parser-linux-amd64.tar.gz
	@if [ -z "$(TAG)" ] || [ -z "$(ARTEFACT)" ]; then \
		echo "Usage: make verify-release TAG=tools/v2.8.0 ARTEFACT=da-parser-linux-amd64.tar.gz"; \
		echo "       (optional: DOWNLOAD_DIR=./tmp QUIET=1)"; \
		exit 2; \
	fi
	@bash scripts/tools/dx/verify_release.sh \
		--tag "$(TAG)" \
		--artefact "$(ARTEFACT)" \
		$(if $(DOWNLOAD_DIR),--download-dir $(DOWNLOAD_DIR)) \
		$(if $(QUIET),--quiet)
