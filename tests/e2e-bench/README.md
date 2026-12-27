# tests/e2e-bench — 端到端告警延遲

> 量「改了 `conf.d` 到收到通知」要多久。用 docker compose 起一套完整的 stack，由 driver 反覆觸發告警並記時。

怎麼讀結果、五個時間點的定義與歷次基準，見 [Benchmark Playbook](../../docs/internal/benchmark-playbook.md#端到端告警延遲)。這頁只講怎麼執行和修改這套工具。

## 執行

在 repo 根目錄：

```bash
make bench-e2e                   # 30 輪，約 5 到 8 分鐘
make bench-e2e COUNT=10          # 快速試跑
make bench-e2e-aggregate         # 算 P50／P95／P99 與信賴區間
```

結果與各服務的 log 都在 `bench-results/`。執行完會自動清掉 stack。

每支 PR 不跑這個測試，因為太久。[`bench-e2e-record.yaml`](../../.github/workflows/bench-e2e-record.yaml) 每月在 `main` 跑一次，也能手動執行。

## 測試資料

用 `E2E_FIXTURE_KIND` 選：

| 種類 | 內容 |
|---|---|
| `synthetic-v2`（預設） | 產生的資料，租戶大小不均，較接近真實 |
| `synthetic-v1` | 產生的資料，租戶大小一致；只用來和早期的結果比 |
| `customer-anon` | 去識別化的客戶資料，不在 git 裡。取得方式見 [說明](fixture/customer-anon/README.md) |

`gate_status` 只對 `customer-anon` 有意義：它的 P95 與最近一次 `synthetic-v2` 相差 30% 以內是 `passed`；超過是 `failed`，表示合成資料不能代表真實情況；沒有設 `BASELINE_GLOB`，或沒有量到觸發，是 `pending`。跑合成資料時一律是 `pending`，這是正常的。結論寫在彙總的 `e2e-*.json`。

## 每輪的輸出

`bench-results/per-run-<編號>.json`：

```json
{
  "run_id": 7,
  "warm_up": false,
  "fixture_kind": "synthetic-v2",
  "gate_status": "pending",
  "fire": {
    "T0_unix_ns": 1714032001000000000,
    "T1_unix_ns": 1714032001050000000,
    "T2_unix_ns": 1714032001195000000,
    "T3_unix_ns": 1714032005120000000,
    "T4_unix_ns": 1714032005165000000,
    "stage_ms": {"A": 50, "B": 145, "C": 3925, "D": 45},
    "e2e_ms": 4165,
    "stage_ab_skipped": false
  },
  "resolve": {
    "T0_unix_ns": 1714032015000000000,
    "T1_unix_ns": 1714032015048000000,
    "T2_unix_ns": 1714032015190000000,
    "T3_unix_ns": 1714032020110000000,
    "T4_unix_ns": 1714032020155000000,
    "stage_ms": {"A": -1, "B": -1, "C": 4920, "D": 45},
    "e2e_ms": 5155,
    "stage_ab_skipped": true
  }
}
```

`stage_ms` 的 `-1` 表示沒有量到。解除告警時不改設定，所以 A、B 兩段一定是 `-1`。

## 失敗時

| 看到 | 怎麼查 |
|---|---|
| driver 停在 `polling exporter gauge` | exporter 沒完成第一次掃描，看它的 log 有沒有解析錯誤 |
| 所有 `T3_unix_ns` 都是 0 | 告警規則沒有觸發，在 compose 網路內查 Prometheus 的 `/api/v1/alerts`（port 沒有開到主機） |
| receiver 沒收到任何通知 | 看 Alertmanager 的 log 有沒有送出失敗 |
| `upstream exporter not ready` | 啟動太慢，調高 `WAIT_SERVICES_TIMEOUT_S`（預設 60 秒）；Windows 見下方 |

## 修改時要守住的條件

- **driver 要在 compose 裡執行**，所有時間點才會來自同一個時鐘。
- **不要把 C 段拆成抓取與評估**。兩者各自每 5 秒一次、互不同步，拆開只會量到隨機的時間差。
- **Alertmanager 維持 `group_wait: 0s` 與 `send_resolved: true`**。合併等待不屬於要量的延遲，解除階段也需要第二次通知。
- **每輪用自己的租戶 `bench-run-<編號>`**，結束時刪掉推到 Pushgateway 的指標，避免影響下一輪。
- **receiver 沒有認證**，不要把它的 port 開到外部網路。

這套工具不涵蓋 Kubernetes 的部分：Service discovery、滾動更新、RBAC、NetworkPolicy。

## 手動執行每一步

要停在中間檢查時用：

```bash
cd tests/e2e-bench

# 0. The fixture generator reads the platform defaults through da-guard.
make -C ../.. da-guard-build
export DA_GUARD_BINARY="$(cd ../.. && pwd)/.build/da-guard"

# 1. Generate a fixture once.
python3 ../../scripts/tools/dx/generate_tenant_fixture.py \
    --layout synthetic-v2 --count 1000 --with-defaults \
    --extra-defaults bench_trigger=50 \
    --output fixture/synthetic-v2/conf.d --seed 42

# 2. Stage the chosen fixture into the run-time `active` dir.
mkdir -p fixture/active/conf.d
cp -r fixture/synthetic-v2/conf.d/* fixture/active/conf.d/
# The generator writes its files 0600; the exporter container reads them
# as another uid, so make them readable (the fixture is synthetic).
chmod -R a+rX fixture/active/conf.d

# 3. Pre-create the bench-run-{i} placeholder files (driver
#    mutates these mid-run; pre-creating avoids fsnotify
#    create-vs-modify event-path divergence). The value must differ
#    from the 100 the driver writes, or no reload happens.
for i in $(seq 0 30); do
    cat > "fixture/active/conf.d/bench-run-${i}.yaml" <<EOF
tenants:
  bench-run-${i}:
    bench_trigger: "1"
EOF
done

# 4. Run the harness. COUNT=N means 1 warm-up run + N measurement runs.
#    `--abort-on-container-exit driver` waits specifically for *driver*
#    to exit (it terminates naturally after COUNT+1 cycles), avoiding a
#    bring-down on receiver/exporter unrelated exits.
#    Create bench-results/ yourself: Docker would create it owned by root,
#    and step 5 could not write its report there.
mkdir -p bench-results
COUNT=30 docker compose up --build --abort-on-container-exit driver

# 5. Inspect per-run outputs and run aggregator.
ls bench-results/
cat bench-results/per-run-0001.json | jq
python3 aggregate.py
cat bench-results/e2e-*.json | jq

# 6. Cleanup.
docker compose down -v
```

## Windows host direct run

直接在 Windows 執行（不經 dev container）時，設定檔透過 Docker Desktop 掛載會非常慢，1000 個租戶的第一次掃描約要 11 分鐘。解法是把資料複製進 named volume（[`docker-compose.volume-override.yml`](docker-compose.volume-override.yml)）。

先做上一節的步驟 1 到 3，再依你的 shell 執行。

**Git Bash**：

```bash
cd tests/e2e-bench

# One-time: create + pre-populate the named volume from the staged
# fixture. MSYS_NO_PATHCONV=1 stops MSYS from rewriting the /dst and
# /src container paths; `pwd -W` yields a C:/... host path Docker
# accepts verbatim.
docker volume create e2ebench-fixture
MSYS_NO_PATHCONV=1 docker run --rm \
    -v e2ebench-fixture:/dst \
    -v "$(pwd -W)/fixture/active/conf.d:/src" \
    alpine sh -c 'cp -r /src/. /dst/'

# Run with the override + a generous pre-flight budget.
WAIT_SERVICES_TIMEOUT_S=900 COUNT=30 docker compose \
    -f docker-compose.yml -f docker-compose.volume-override.yml \
    up --build --abort-on-container-exit driver

# Aggregate + cleanup. (`py` — the Windows launcher; `python3` on a
# Windows host is often just the Microsoft Store alias.)
py aggregate.py
docker compose -f docker-compose.yml -f docker-compose.volume-override.yml down -v
docker volume rm e2ebench-fixture
```

**PowerShell**：

```powershell
cd tests\e2e-bench

# One-time: create + pre-populate the named volume from the staged fixture.
docker volume create e2ebench-fixture
docker run --rm -v e2ebench-fixture:/dst -v "${PWD}\fixture\active\conf.d:/src" alpine sh -c 'cp -r /src/. /dst/'

# Run with the override + a generous pre-flight budget (no inline
# VAR=x prefix in PowerShell — set $env: first).
$env:WAIT_SERVICES_TIMEOUT_S = '900'; $env:COUNT = '30'
docker compose -f docker-compose.yml -f docker-compose.volume-override.yml up --build --abort-on-container-exit driver

# Aggregate + cleanup.
py aggregate.py
docker compose -f docker-compose.yml -f docker-compose.volume-override.yml down -v
docker volume rm e2ebench-fixture
```

named volume 是當下的複本。重新產生或更換測試資料後，要再執行一次複製那一步。
