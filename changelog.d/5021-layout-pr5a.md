---
section: Changed
topic: dx
issues: [5021]
created: 2026-12-20T02:50:00+00:00
---
- **腳本與測試資產的位置收斂（dx；[#5021](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5021)）**：⚠️ 根目錄 `test/` 併入 `tests/manual/`（手動跑的真叢集驗證腳本，pytest 不收集）；`scripts/dx/` 的 `generate_adr_index.py`、`generate_planning_index.py` 搬到 `scripts/tools/dx/`（`make adr-index`、`make planning-index` 不變）；`check_aria_references.py` 搬到 `scripts/tools/lint/`。`scripts/tools/_lib_python.py` 門面刪除，從它 import 的程式改從定義模組（`_lib_io`、`_lib_validation`、`_lib_constants`、`_lib_i18n`、`_lib_prometheus`）import。`check_structure` 寫明 `scripts/ops/` 放什麼，並擋 `scripts/ops/` 下的 `_lib_*.py` 與 pre-commit 從 `scripts/tools/lint/` 以外執行的 `check_*`。
