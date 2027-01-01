---
title: "Tests — 測試放哪、怎麼跑"
audience: [contributors, ai-agent]
lang: zh
---

# Tests — 測試放哪、怎麼跑

> 第一次來 `tests/` 先看這頁：要寫的測試放哪裡、怎麼執行、CI 會不會跑到。

寫法、共用 helper 與 marker 見 [Test Map](../docs/internal/test-map.md)；測試失敗或時好時壞見[測試排錯](../docs/internal/testing-playbook.md)。

## 測試放哪

| 被測的東西 | 放這裡 |
|---|---|
| `scripts/tools/ops/foo.py`（`dx`、`lint` 同理） | `tests/ops/test_foo.py` |
| 跨多個檔案，或不確定放哪 | `tests/shared/test_<主題>.py` |
| Go 程式 | 與程式碼同目錄的 `*_test.go`，不在 `tests/` |
| portal 元件的邏輯 | `tools/portal/tests/<元件>.test.tsx` |
| 使用者在瀏覽器裡的操作、畫面比對 | [`tests/e2e/`](e2e/README.md) |
| rule pack 告警會不會觸發 | `tests/rulepacks/` |
| Helm chart 渲染結果 | `tests/helm/` |
| tenant-api 的回應符合 OpenAPI | [`tests/contract/`](contract/README.md) |
| 聯邦查詢的整條請求路徑 | [`tests/federation-e2e/`](federation-e2e/README.md) |
| 改設定到收到告警的延遲 | [`tests/e2e-bench/`](e2e-bench/README.md) |
| 真實的 OBI 量到的請求指標算給哪個租戶 | [`tests/obi-e2e/`](obi-e2e/README.md) |

`tests/manual/` 是要人工對真叢集執行的腳本，pytest 與 CI 都不跑。

## 怎麼跑

| 想做什麼 | 指令 |
|---|---|
| 全部 Python 測試 | `make test` |
| 一個檔案 | `python3 -m pytest tests/ops/test_foo.py -q` |
| 名稱符合的測試 | `make test ARGS="-k <pattern>"` |
| 覆蓋率 | `make coverage` |
| Go 測試 | `make dc-go-test`（在 dev container 執行；本機裝了 Go 也可直接 `go test`） |
| portal 單元測試 | `make test-portal` |
| 瀏覽器測試 | `make test-e2e`，單一檔案加 `ARGS="saved-views.spec.ts"` |

Python 測試不必進 dev container；要在裡面跑用 `make dc-test`。

## CI 跑什麼

每支 PR 都跑 Python、Go、portal 與瀏覽器測試，沒有依路徑跳過。完整的 job 以 [`ci.yml`](../.github/workflows/ci.yml) 為準。

例外是慢測試：標了 `pytest.mark.slow` 的不在 PR 跑，改由 `Nightly Slow Tests` 每晚跑，失敗不擋 PR。`make test` 會跑全部，包括慢的。Go 的 `-race` 另有每晚重複多次的版本，同樣不擋 PR。

## 寫測試時

- **先找現成的 helper**：Python 看 `tests/factories.py`，瀏覽器測試看 `tests/e2e/fixtures/`。
- **掃整個 repo 用 `tests/_tree.py` 的 `repo_files()`**，不要用 `REPO_ROOT.rglob()`：後者會走進 `node_modules` 與其他 worktree 的副本。
- **不要寫死 tenant id**（例如 `db-a`），用 factory 產生。
- **不要用固定時間的 `sleep` 等結果**，輪詢到條件成立為止。
- **Go 的 setup 用 `require`**，失敗就停；`assert` 會帶著壞掉的狀態繼續跑。
- **marker 要先登記**在 `pyproject.toml`，沒登記的會讓收集失敗。
