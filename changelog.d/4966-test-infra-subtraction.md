---
section: Changed
topic: ci
issues: [4966]
created: 2026-12-18T17:07:31+00:00
---
- **測試基礎設施減法與 slow 分流（tests；[#4966](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4966)）**：Hypothesis、benchmark 與 pipeline 整合三支測試改掛 `slow` marker，主 CI 以 `-m "not slow"` 跳過、新增 `nightly-slow-tests.yaml` 每晚跑（原本被 `--ignore` 後沒有任何 workflow 跑過）；沒有選擇器在用的 marker 一併移除，pytest 改開 `--strict-markers`，拼錯的 marker 成為收集錯誤。coverage 改用 `exclude_also`，`pass` 只排除獨立成行的 `pass`，不再誤排含 password／bypass 字樣的整段程式。`fail_under` 從早已過時的 75 改為目前實測值（約 93%）往下取整的 92，之後只升不降。缺 helm 的測試改用 `@pytest.mark.needs_helm`（在任何 fixture 之前判定，走 `helm_required` 閘門）；`docs/internal/test-map.md` 的 helper 表改由 docstring 生成（`make test-infra-table`，hook `test-infra-table-check` 守漂移）。測試改經共用入口讀 Python 原始碼（`tests/_pysource.py`）、workflow 與 pre-commit 設定（`load_workflow`／`load_precommit`，有 libyaml 就用，每個行程解析一次）與渲染 chart（`tests/_helm.py`），`tests/lint/test_test_source_shapes.py` 以 AST 擋下重新手寫的同類形狀。
