# ============================================================
# make/escape-hatch.mk — Windows 逃生門與 .git/index 修復
# ============================================================
# 由根 Makefile 依序 include（順序的理由見那裡）。⛔ 不要在這裡加會重建
# 任何 makefile 的規則（tests/ops/test_lib_makefile.py 的 unsafe_rules）。

.PHONY: win-commit
win-commit: ## Windows 逃生門：sandbox hook-gate → Windows stage/commit/push。用：make win-commit MSG=_msg.txt FILES="a b" [SKIP=hook1,hook2] [SKIP_HOOKS=1]
	@if [ -z "$(MSG)" ]; then echo "❌ MSG is required. e.g. make win-commit MSG=_msg.txt"; exit 1; fi
	@if [ ! -f "$(MSG)" ]; then echo "❌ Message file not found: $(MSG)"; exit 1; fi
	@echo "=== Windows Escape Hatch: hook-gate + commit + push ==="
	@echo "  MSG=$(MSG)  FILES=$(FILES)  SKIP=$(SKIP)  SKIP_HOOKS=$(SKIP_HOOKS)"
	@# --- [1/3] Sandbox hook gate -----------------------------------------
	@# The Windows-side COMMIT uses --no-verify internally (trap #36: pre-commit
	@# hooks hardcode Linux python path). We close that gap HERE by running
	@# pre-commit on the Linux side against the FILES list, which has a
	@# complete Python+pyyaml env (its files still come through the FUSE
	@# mount — see run_hooks_sandbox.sh). SKIP_HOOKS=1 bypasses for
	@# emergencies (e.g. runner crash); use sparingly.
	@# ⛔ [3/3] push is NOT in that picture any more (#1487): it dropped
	@# --no-verify, so git runs the pre-push hook on the Windows side. Two of
	@# the three guards still stand down there — the wrapper sets
	@# MKDOCS_STRICT_BYPASS=1 and GIT_PREFLIGHT_BYPASS=1 by name — so the one
	@# actually judging is the direct-push-to-main gate, the one with no flag.
	@if [ -z "$(FILES)" ]; then \
		echo "--- [1/3] Hook gate SKIPPED (FILES empty) ---"; \
	elif [ "$(SKIP_HOOKS)" = "1" ]; then \
		echo "--- [1/3] Hook gate BYPASSED (SKIP_HOOKS=1) ---"; \
	else \
		echo "--- [1/3] Sandbox hook gate ---"; \
		SKIP="$(SKIP)" bash scripts/ops/run_hooks_sandbox.sh $(FILES) || { \
			echo ""; \
			echo "❌ Sandbox hooks failed. Fix the issues above, then retry."; \
			echo "   Emergency bypass: make win-commit ... SKIP_HOOKS=1"; \
			exit 1; \
		}; \
	fi
	@echo ""
	@echo "--- [2/3] Windows stage + commit ---"
	@# Only WSL runs the batch from here (#2248). A Windows_NT branch used to
	@# call `cmd.exe /c` from Git Bash: MSYS rewrote `/c` as a path, cmd.exe
	@# started interactive, read EOF and returned 0, and the recipe printed
	@# Done with nothing committed. A Windows host has no make by default, so
	@# that branch is gone -- there the else branch prints the three commands.
	@if [ -x /mnt/c/Windows/System32/cmd.exe ]; then \
		CMD_EXE="/mnt/c/Windows/System32/cmd.exe"; \
		if [ -n "$(FILES)" ]; then \
			$$CMD_EXE /c "scripts\\ops\\win_git_escape.bat add $(FILES)" || exit 1; \
		fi; \
		SKIP="$(SKIP)" $$CMD_EXE /c "set SKIP=$(SKIP)&& scripts\\ops\\win_git_escape.bat commit-file $(MSG)" || exit 1; \
		echo ""; \
		echo "--- [3/3] Windows push ---"; \
		$$CMD_EXE /c "scripts\\ops\\win_git_escape.bat push" || exit 1; \
		echo "✅ Done (hook-gated + committed + pushed)"; \
	else \
		echo ""; \
		echo "⚠  No WSL cmd.exe here: this recipe does not run the Windows batch itself."; \
		echo "   Hooks already ran above. Copy/paste the following into Windows cmd.exe (repo root):"; \
		echo ""; \
		if [ -n "$(FILES)" ]; then \
			echo "     scripts\\ops\\win_git_escape.bat add $(FILES)"; \
		else \
			echo "     REM (skip add — assumes files already staged)"; \
		fi; \
		echo "     set SKIP=$(SKIP)"; \
		echo "     scripts\\ops\\win_git_escape.bat commit-file $(MSG)"; \
		echo "     scripts\\ops\\win_git_escape.bat push"; \
		echo ""; \
		echo "   (從 MCP 環境：用 Desktop Commander 的 cmd shell 執行上面三行。)"; \
	fi

.PHONY: recover-index
recover-index: ## .git/index 損壞逃生門：從 HEAD 重建 .git/index (只要提到 CHECK＝只診斷不修)
	@# The SIGNAL IS THAT THE OPERATOR TYPED `CHECK`, not what they set it to.
	@# Two earlier versions both let a typo repair instead of diagnose:
	@#   `= "1"`  sent CHECK=true / CHECK=yes down the REPAIR path;
	@#   `-n …`   still sent `CHECK=` and `CHECK=$UNSET_VAR` there, and an empty
	@#            exported CHECK becomes a make variable too — so someone who
	@#            typed the word CHECK got their staging area discarded.
	@# `origin` distinguishes "defined, possibly empty" from "never mentioned",
	@# which is the actual question. Repair stays reachable only by saying nothing.
	@if [ "$(origin CHECK)" != "undefined" ]; then \
		bash scripts/ops/recover_index.sh --check; \
	else \
		bash scripts/ops/recover_index.sh; \
	fi
