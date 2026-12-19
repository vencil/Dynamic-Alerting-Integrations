#!/usr/bin/env bash
# dc_go_test.sh — Go test dispatcher for `make dc-go-test`（在 Dev Container 內執行）。
#
# 背景（測試 ROI r6 D 波）：
#   repo root 沒有 go.work——在 root 跑 `go test ./...` 直接失敗
#   （"directory prefix . does not contain main module"）。Go tests 必須
#   逐 module 目錄跑。本 script 從 git 追蹤的 go.mod 導出 module 清單
#   （例外寫在下方），並支援 package-scoped 縮小範圍：
#
#   make dc-go-test                                     # 全部 module（預設）
#   make dc-go-test MOD=tenant-api                      # 單 module
#   make dc-go-test PKG=./internal/rbac/...             # 單 package（module 自動推斷）
#   make dc-go-test MOD=tenant-api ARGS="-run TestX -v" # 額外 go test flags
#
# 增量原則：本機（container）go test 靠 Go build/test cache 天然增量——
# 只重跑受改動影響的 package（單 package 通常秒級）。**勿在此加 -count=1**：
# 那是 CI-only flag（CI 用它防 cache 遮 flake；ci.yml 已有）。
#
# 與 CI 的其餘刻意 delta（皆 CI-only、不進本 script 預設）：
#   - -race：CI 兩個 component job 與 receiver job 都帶；本機需要時 ARGS="-race"。
#   - tenant-api 的 `-tags forge_e2e` compile-check（ci.yml 獨立 step）：
#     build-tag gated E2E 包，本 script 不涵蓋。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

# Module 清單由 `git ls-files '*go.mod'` 導出（#5021 PR-4）：以前這裡手寫一份，
# repo 加一個 Go module 時不會跟著有。下面兩張表只寫「例外」，各附理由；
# tests/ops/test_dc_go_test.py 擋住指向不存在 module 的列。
#
# 不跑的 module（module-dir|理由）：
EXCLUDED=(
  "components/threshold-exporter/app/third_party/yaml.v3|vendored 上游原碼，測試屬上游；逐 byte 守衛是 tests/ops/test_vendored_yaml_v3.py"
)
# 預設 package 不是 ./... 的 module（module-dir|packages）：
#   tenant-api 只跑 ./cmd/... ./internal/...（可測的 code 只在這兩處；
#   test/forgee2e 有 build tag，CI 另一個 step 編譯它）。
PKG_OVERRIDES=(
  "components/tenant-api|./cmd/... ./internal/..."
)
# 短名（alias|module-dir），只為 MOD= 好打；沒有短名的 module 用目錄路徑指定。
ALIASES=(
  "exporter|components/threshold-exporter/app"
  "tenant-api|components/tenant-api"
  "da-read|components/da-read"
  "am-inhibit|tests/alertmanager-inhibit"
  "oauth2-proxy|tests/oauth2-proxy"
  "pss|tests/pss"
  "receiver|tests/e2e-bench/receiver"
  "bench-filter|scripts/tools/ops"
  "bench-canary|scripts/tools/ops/bench-canary"
)

_table_get() { # <key> <table entries...> → 印出 key 對應的值；沒有回 1
  local key="$1" e; shift
  for e in "$@"; do
    [ "${e%%|*}" = "$key" ] && { printf '%s\n' "${e#*|}"; return 0; }
  done
  return 1
}

# alias|module-dir|default-packages，順序照 git ls-files。
MODULES=()
while IFS= read -r gomod; do
  dir="${gomod%/go.mod}"
  [ "$gomod" = go.mod ] && dir=.  # 根目錄的 go.mod 沒有 / 可去
  _table_get "$dir" "${EXCLUDED[@]}" >/dev/null && continue
  pkgs="$(_table_get "$dir" "${PKG_OVERRIDES[@]}")" || pkgs="./..."
  alias="$dir"
  for e in "${ALIASES[@]}"; do [ "${e#*|}" = "$dir" ] && alias="${e%%|*}"; done
  MODULES+=("$alias|$dir|$pkgs")
# safe.directory：make dc-go-test 經 raw docker exec 以 root 跑，bind mount 的
# 檔案屬主機使用者，git 會以 dubious ownership 拒讀、清單變空（#5021 PR-4 review）。
done < <(git -c safe.directory="$ROOT" -C "$ROOT" ls-files '*go.mod' | grep -E '(^|/)go\.mod$')
if [ "${#MODULES[@]}" -eq 0 ]; then
  echo "❌ git ls-files 找不到任何 go.mod（不在 git checkout 裡？）" >&2
  exit 2
fi
ALIAS_NAMES="$(printf '%s\n' "${MODULES[@]}" | cut -d'|' -f1 | paste -sd/ - | sed 's#/# / #g')"

if [ "${1:-}" = "--list" ]; then
  # 測試與人看用：alias|module-dir|default-packages，一行一個。
  printf '%s\n' "${MODULES[@]}"
  exit 0
fi

MOD="" PKG=""
EXTRA=()
while [ $# -gt 0 ]; do
  case "$1" in
    --mod) MOD="$2"; shift 2 ;;
    --pkg) PKG="$2"; shift 2 ;;
    --) shift; EXTRA+=("$@"); break ;;
    *) EXTRA+=("$1"); shift ;;
  esac
done

run_mod() { # <module-dir> <pkg-pattern...>
  local dir="$1"; shift
  echo "=== go test [${dir}] $* ${EXTRA[*]:-}"
  (cd "$ROOT/$dir" && go test "$@" ${EXTRA[@]+"${EXTRA[@]}"})
}

resolve_mod() { # <alias-or-dir> → 全域 R_DIR / R_PKGS
  local m alias dir pkgs
  for m in "${MODULES[@]}"; do
    IFS='|' read -r alias dir pkgs <<<"$m"
    if [ "$1" = "$alias" ] || [ "$1" = "$dir" ]; then
      R_DIR="$dir"; R_PKGS="$pkgs"; return 0
    fi
  done
  if [ -f "$ROOT/$1/go.mod" ]; then R_DIR="$1"; R_PKGS="./..."; return 0; fi
  return 1
}

if [ -n "$MOD" ]; then
  if ! resolve_mod "$MOD"; then
    echo "❌ unknown module '$MOD'（aliases: ${ALIAS_NAMES}，或含 go.mod 的目錄路徑）" >&2
    exit 2
  fi
  # shellcheck disable=SC2086  # pkg patterns 有意 word-split
  if [ -n "$PKG" ]; then run_mod "$R_DIR" $PKG; else run_mod "$R_DIR" $R_PKGS; fi
  exit 0
fi

if [ -n "$PKG" ]; then
  # 從 package path 推斷 module（./internal/rbac/... → 樹裡含 internal/rbac
  # 的那個 module）。0 個或多個命中 → 要求顯式 MOD。
  sub="${PKG#./}"; sub="${sub%/...}"; sub="${sub%/}"
  matches=()
  for m in "${MODULES[@]}"; do
    IFS='|' read -r alias dir _pkgs <<<"$m"
    [ -d "$ROOT/$dir/$sub" ] && matches+=("$dir")
  done
  case "${#matches[@]}" in
    1)
      # shellcheck disable=SC2086
      run_mod "${matches[0]}" $PKG; exit 0 ;;
    0)
      echo "❌ PKG '$PKG' 不在任何 Go module 底下（${ALIAS_NAMES}）。改用 MOD=<alias> 指定。" >&2
      exit 2 ;;
    *)
      echo "❌ PKG '$PKG' 命中多個 module：${matches[*]}——用 MOD=<alias> 消歧。" >&2
      exit 2 ;;
  esac
fi

# 預設：跑全部 CI-covered modules（沿續 dc-go-test 的「整套」語意）。
rc=0
for m in "${MODULES[@]}"; do
  IFS='|' read -r alias dir pkgs <<<"$m"
  # shellcheck disable=SC2086
  run_mod "$dir" $pkgs || rc=$?
done
exit $rc
