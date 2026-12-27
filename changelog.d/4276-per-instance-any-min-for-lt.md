---
section: Changed
topic: custom-alerts
issues: [4276]
breaking: true
created: 2026-12-09T16:51:51+00:00
---
- **⚠️ breaking：`<`／`<=` 的 threshold 與 raw 模式 forecast 告警改為任一實例越線就響（custom-alert 編譯器；[#4276](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4276)）**：先前這兩種 recipe 不論 op 一律以 `max` 聚合同一組的實例，寫 `<`／`<=` 時要全部實例都低於才響；現在 `<`／`<=` 以 `min` 聚合，任一實例低於即響（`>`／`>=` 照舊 `max`）。每個 recipe 的實例語意宣告在 `recipe_contract.json` 的 `instances`（`per_instance_any`／`tenant_total`），也寫進 `rule-packs/recipes/*.yaml`；其他 recipe 不變。raw 模式 forecast 另外改成**先逐實例預測、再聚合**（`>`／`>=` 也一樣）：先前預測的是聚合後的序列，而 `min`／`max` 挑的是當下值最極端的實例，一個平穩的實例會遮住正朝閾值下降（或上升）的另一個實例。告警的 label set 不變，fingerprint 與 `for:` 狀態不受影響。recipe_id 不變，所以規則包要用含此修正的 da-tools／da-guard 重新編譯才生效，舊工具編出的包維持舊語意。⚠️ 重編後 raw 模式 forecast 的 base record 換名（`custom:fcbase:<id>` → `custom:fcinst:<id>`，每個實例一條序列而非每組一條）：歷史從零開始，各實例累積超過 3 個樣本前不會響，之後一個 lookback（2 × horizon，至少 1h）內以較短的歷史擬合斜率；舊聚合序列的樣本不會與新序列進同一個 lookback，因此不會因新舊語意的落差假響。recording rule 的序列數隨實例數增加。
