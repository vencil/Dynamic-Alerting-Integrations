# ============================================================
# Makefile — Dynamic Alerting Integrations
# ============================================================
SHELL := /bin/bash
# ⛔ pipefail（#5021 B3）：沒有它，recipe 裡 `a | tail -3` 的結束碼是 tail 的，
# a 失敗也回 0（contract-test 的 pip install 就這樣吞錯）。代價是「下游提早
# 結束」的管線會因上游收到 SIGPIPE 而轉紅：`x | grep -q`、`x | awk '{...; exit}'`、
# `x | head` 不要寫在 recipe 裡——改成先把輸出收進變數再比對（`case`），
# 或讓下游讀完全部輸入。⚠️ 只管 make 自己起的 shell：`bash -c '…'`、dx-run
# 等內層 shell 不繼承，要在裡面自己 `set -o pipefail`。
.SHELLFLAGS := -o pipefail -c
.DEFAULT_GOAL := help

# ── pytest-xdist worker 數（make test / coverage 共用）──
# ⚠️ 這個數字是效能參數，不是正確性參數。本 repo 的測試大量 spawn 子程序
# （sys.executable、git）並各自帶 timeout=10~300；子程序被環境拖慢到超過
# 那個 timeout 就是 subprocess.TimeoutExpired——Windows host 與 Linux 容器
# 都量到過、6 與 16 個 worker 都出現過，改 worker 數消不掉它（根治是少
# spawn + 共用 runner，見 test-map.md §平行 vs 循序）。
# 預設 auto、不分平台：曾經給 Windows host 設 6，依據只有「6 與 16 wall
# 相同」——那證明 6 沒有損失，沒證明 auto 有損失，而一個 OS 分支會讓讀者
# 以為 Windows 有問題。這套測試 spawn-bound，多開 worker 收益有限；想調就
# 自己量：make test PYTEST_WORKERS=6。
PYTEST_WORKERS ?= auto
# make test / test-serial / coverage 共用的排除：federation-e2e 要 docker-compose
# 起整套 gateway，只由 `make federation-e2e` 跑。
PYTEST_IGNORE := --ignore=tests/federation-e2e

# 所有 recipe 的 Python 一律跑在 UTF-8 mode（PEP 540；與逐行 `-X utf8` 等價，
# 實測 `PYTHONUTF8=1 python foo.py` 與 `python -X utf8 foo.py` 行為相同）。
#
# 為什麼需要：CPython 到 3.14 為止，`subprocess(..., text=True)` 沒帶 `encoding=`
# 時用 **locale codec** 解碼子行程輸出。在 zh-TW Windows host（cp950）上，讀本
# repo 自己的中文 commit subject 就會炸 `UnicodeDecodeError: 'cp950' codec can't
# decode byte 0x8f`——而且例外是在 subprocess 的 reader thread 裡拋的，呼叫端只
# 拿到 `stdout=None`，接著在下一行炸一個看似無關的 `AttributeError`。
# pre-commit 的 python entry 全都帶 `-X utf8`，所以 hook 路徑一直免疫；make/*.mk
# 裡的 Python 呼叫則一個都沒有，`make <target>` 才是真正的曝險面。
#
# ⛔ 這是**入口止血、不是修法**：真正的修法是讓每個 subprocess 呼叫自己 pin
# `encoding=`（#1374 追蹤，136 站）。UTF-8 mode 會讓那類缺陷在本機**看不出來**，
# 所以別因為這行存在就認為 #1374 可以關掉。
# ⚠️ export 不會跨過 `docker exec`；容器內的呼叫不吃這行，但容器 locale 本來就是
# UTF-8，沒有曝險。`make dc-*` 因此不需要額外處理。
# ⚠️ 用 export 而非逐行 `-X utf8`，是因為逐行版蓋不到 `bash xxx.sh` 間接叫起的
# Python（實測 export 會傳進巢狀 bash），而且下一個新增的呼叫一定會被漏掉。
export PYTHONUTF8=1

CLUSTER  := dynamic-alerting-cluster
TENANT   ?= db-a
COMP     ?= threshold-exporter
ENV      ?= local
OCI_REGISTRY ?= ghcr.io/vencil

# ----------------------------------------------------------
# 目標分在 make/*.mk（#5021 PR-6b）
# ----------------------------------------------------------
# ⛔ 明確列出檔名，不用 $(wildcard make/*.mk)：
#   - `make help` 依 MAKEFILE_LIST 的順序印，這張清單的順序就是 help 的順序；
#   - make/go-binaries.mk 必須第一個讀（它的 `:=` 變數會在別檔的規則行展開）；
#   - 新增一個 .mk 要在這裡加一行，漏加由 tests/ops/test_makefile_split.py 擋，
#     不會因為檔案剛好放進目錄就被讀、或被漏讀而沒人發現。
include \
  make/go-binaries.mk \
  make/cluster.mk \
  make/bench.mk \
  make/component.mk \
  make/workflow.mk \
  make/escape-hatch.mk \
  make/devcontainer.mk \
  make/load.mk \
  make/config.mk \
  make/versions.mk \
  make/pre-tag.mk \
  make/generate.mk \
  make/rulepack.mk \
  make/contracts.mk \
  make/lint.mk \
  make/test.mk \
  make/portal.mk \
  make/verify-diff.mk \
  make/release.mk \
  make/local.mk

# help 依檔案順序印：先 include 的各檔、最後才是本檔（help 自己的那行一直在最後）。
# grep -h：多個檔時 grep 會在每行前加檔名，awk 就切錯欄。target 名可含數字（bench-e2e、test-e2e…）。
HELP_SOURCES = $(filter-out $(firstword $(MAKEFILE_LIST)),$(MAKEFILE_LIST)) $(firstword $(MAKEFILE_LIST))

.PHONY: help
help: ## 顯示說明
	@grep -hE '^[a-zA-Z0-9_-]+:.*?## .*$$' $(HELP_SOURCES) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-20s\033[0m %s\n", $$1, $$2}'
	@# <name>-build 由 GO_BINARY_BUILD_RULE 產生，上面的 grep 看不到（#5021 PR-4）。
	@$(foreach t,$(GO_BINARY_BUILD_TARGETS),printf "  \033[36m%-20s\033[0m %s\n" "$(t)" "從本 repo Go 原始碼建 $(t:-build=) 到 .build/$(t:-build=)（$(GO_BINARY_IMAGE_$(t)) 映像已內建）";)
