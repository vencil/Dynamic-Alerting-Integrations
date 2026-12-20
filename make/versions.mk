# ============================================================
# make/versions.mk — 版號與計數一致性、CI 依賴鎖檔
# ============================================================
# 由根 Makefile 依序 include（順序的理由見那裡）。⛔ 不要在這裡加會重建
# 任何 makefile 的規則（tests/ops/test_lib_makefile.py 的 unsafe_rules）。

# 這個 target 是 pre-tag 唯一的版號閘門——`make pre-tag` 不跑 pytest，所以
# 任何「只有測試抓得到」的守門員對 release 而言等於不存在（#1407 第二輪）。
# 因此以下六種診斷全部由 `--check` 自己在 runtime 判定，不靠 tests/dx/：
#   DRIFT      版號引用落後 SSOT
#   DEAD       規則的 pattern 撈不到（檔案在、句型變了）
#   MISSING    規則指向的檔案不存在
#   GLOB-EMPTY glob 展開到 0 個檔案（整條規則對所有 gate 隱形）
#   GLOB-DEAD  glob 展開到檔案、但整棵樹一個都沒撈到
#   NO-SSOT    某條版號線讀不到 source-of-truth（該線全部規則未被評估）
# `--scope` 過濾後剩 0 條規則會以 exit 2 擋下，不會回報「一致」。
#
# 第二行 `--sync-counts --check` 同一個理由（#1407 第三輪）：計數規則自己的三種
# 診斷——NO-SOURCE（計數來源讀不到）/ DEAD（句型變了撈不到）/ MISSING（檔案不在）
# ——在 repo 內只有 .github/workflows/validate.yaml 的 version-check job 跑得到，
# 而那支 workflow 只有 pull_request 觸發。「只有 PR job 看得到的守門員」對
# release 而言，跟「只有 pytest 看得到」是同一句話：等於不存在。tag 前必須
# 自己跑一次。
.PHONY: version-check
version-check: $(DA_READ_PREREQ) ## 檢查版號一致性 + 計數一致性 (CI lint 用；DRIFT/DEAD/MISSING/GLOB-EMPTY/GLOB-DEAD/NO-SSOT/NO-SOURCE 皆會 fail)
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/bump_docs.py --check
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/bump_docs.py --sync-counts --check

# #3857：計數的寫回入口。直接跑 `bump_docs.py --sync-counts` 在沒有 .build/、
# 也沒設 DA_READ_BINARY 的乾淨樹上會以 exit 2 失敗（da-read was not found）；
# 跟 version-check 一樣掛 $(DA_READ_PREREQ)，缺 da-read／da-crdecode 就先建。
.PHONY: sync-counts
sync-counts: $(DA_READ_PREREQ) ## 把 README／AGENTS.md 等處的計數寫回與來源一致（只檢查用 make version-check；需要 da-read：DA_READ_BINARY，未設就建 .build/da-read）
	@$(DA_READ_ENV) python3 ./scripts/tools/dx/bump_docs.py --sync-counts

# #5011：requirements/ci-constraints.txt 是 requirements/ci.in 經 uv 編出的鎖檔，
# 不手改。編譯指令、Python 版本與平台的取法都在 scripts/ops/ci_lock.sh（pre-commit
# hook 也呼叫它），這裡只是入口。
.PHONY: ci-lock
ci-lock: ## 由 requirements/ci.in 重編 requirements/ci-constraints.txt（uv；升遞移依賴：UPGRADE=<套件>）
	@bash scripts/ops/ci_lock.sh $(if $(UPGRADE),--upgrade-package $(UPGRADE))

.PHONY: ci-lock-check
ci-lock-check: ## 檢查 requirements/ci-constraints.txt 正是 ci.in 的編譯結果（需連 PyPI；make 對兩種失敗都回 2，要分辨看訊息或直接跑 bash scripts/ops/ci_lock.sh --check：rc 1＝不一致，rc 2＝沒比成）
	@pre-commit run ci-lock-check --all-files
