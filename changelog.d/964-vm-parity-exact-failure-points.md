---
section: Changed
topic: rule-packs
issues: [964]
created: 2026-12-03T16:29:02+00:00
---
- **VM parity gate 釘住每條登記分歧的確切失敗點（rule-packs；[#964](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/964)）**：`vm_deviation_catalog.yaml` 的登記原本只比 `(alert, direction)` 集合，同一個分歧在更多評估時間點失敗（惡化）也放行。現在每條登記以 `failures:` 列出 vmalert-tool 失敗的每個斷言（test、時間點、alert、方向），parity 測試要求完全相同：多一點（惡化、他告警、方向翻轉）或少一點（部分痊癒）都紅，訊息附可貼回的 `failures:` 區塊。同時修正解析：原本以 `testGroupName:` 切分，未命名 test 的告警斷言與 `promql_expr_test` 斷言的失敗會併入前一塊而被丟掉，登記 fixture 裡新增這兩種分歧都會放行；現在逐斷言切分，未命名 test 以 `test: ""` 登記，expr 斷言的分歧不可登記、一律紅。vmalert-tool 在記憶體中評估、結果固定（三條登記各跑 5 次，失敗點全同），所以釘確切點而非筆數加容忍帶。舊欄位 `rules`、`direction` 移除。
