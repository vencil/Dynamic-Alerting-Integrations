---
section: Changed
topic: ci
issues: [5011]
created: 2026-12-19T18:00:00+00:00
---
- **CI 的 Python 釘版改由 uv 編譯產出（[#5011](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5011)）**：CI 直接安裝的套件改寫在新的 `requirements/ci.in`（逐一 `==`，原本的說明註解一起搬過去）；`requirements/ci-constraints.txt` 變成 `make ci-lock` 以 uv 編出的鎖檔，含全部遞移依賴與 `# via` 註記，所有以 `-c` 讀它的地方不必改。既有釘版一個都沒變；新增的是先前沒釘到的遞移依賴（query-exporter 帶進的 aiohttp、sqlalchemy、pydantic 等，以及 pytest-benchmark 的 py-cpuinfo）與編譯用的 uv。新的 pre-commit hook `ci-lock-check` 重編比對（需連 PyPI），`tests/shared/test_ci_constraints_lock.py` 離線檢查鎖檔是編譯產物。升直接依賴改 ci.in 再 `make ci-lock`；升遞移依賴用 `make ci-lock UPGRADE=<套件>`。⚠️ `python-next-minor-probe` 的 glibc 探測以 `-r requirements/ci-constraints.txt` 下載，現在也包含這些新釘的遞移依賴（aiohttp、multidict、yarl、frozenlist、propcache、pydantic-core 都有 C 擴充）：探測問的變成「CI 實際裝的那個版本有沒有下一個 Python minor 的 wheel」，而不是「任何一個版本有沒有」，回報 not ready 的時間可能因此拉長。
