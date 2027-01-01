---
title: "舊追蹤編號對照表"
tags: [internal, dx, planning, redirect]
audience: [contributors, ai-agents]
lang: zh
---

# 舊追蹤編號對照表

在 commit、程式註解或舊 PR 看到 `HA-NN`、`REG-NNN`、`TD-NN`、`TECH-DEBT-NNN` 或三位數的 `TRK-NNN`，來這裡查它是什麼。

**這張表已凍結，不加列、不補空號。** 新的追蹤項目先開 issue，編號就是 `TRK-<issue 號>`，不必登記（規則見 [ADR-501](../adr/501-one-source-for-planning-items.md) §編號政策）。[`check_trk_index_coverage.py`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/scripts/tools/lint/check_trk_index_coverage.py) 讀下面每張表的前兩欄：表上多出凍結時沒有的編號、或 issue 標題引用表上沒有的三位數編號，它就會紅。

## 編號分區

舊前綴換算成 TRK 只要加上區段的起點，尾數不變：

| 區段 | 來自 | 例子 |
|---|---|---|
| TRK-001～099 | `HA-NN` | `HA-11` → `TRK-011` |
| TRK-100～199 | `REG-NNN` | `REG-004` → `TRK-104` |
| TRK-200～299 | `TD-NN`、`TECH-DEBT-NNN`（同一套編號的短寫與長寫） | `TECH-DEBT-005` → `TRK-205` |
| TRK-300～392 | 直接發的 TRK，沒有舊編號 | — |
| TRK-1000 以上 | 追蹤 issue 的號碼 | issue #2150 → `TRK-2150` |

字母尾碼是同一項的子項，換算時保留：`TD-030z` → `TRK-230z`。

舊前綴在歷史文字裡照原樣留著。寫 commit trailer 時要先換成 TRK：`Resolves: TD-028` 會被 CI 直接忽略，也沒有警告（寫法見 [`dev-rules.md`](dev-rules.md) §P1）。

## TRK-300～392：直接發的編號

| TRK | 追蹤 | 主題 |
|---|---|---|
| TRK-300 | [#570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/570) | AI 工具強化（epic） |
| TRK-301 | [#571](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/571) | skill 優先級宣告、精簡 plugin |
| TRK-302 | [#572](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/572) | 高頻 feedback 提升進 CLAUDE.md |
| TRK-303 | [#573](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/573) | 對抗審查加入架構圖漂移檢查 |
| TRK-304 | [#574](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/574) | hook／skill 覆蓋矩陣 |
| TRK-305 | [#575](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/575) | `vibe-subagent-review` skill |
| TRK-306 | [#576](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/576) | `vibe-release` skill |
| TRK-307 | [#577](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/577) | 規則漂移稽核與季度排程 |
| TRK-308 | [#578](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/578) | `vibe-brainstorm` skill |
| TRK-309 | [#579](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/579) | 上游 skill 機制的需求清單 |
| TRK-310 | [#581](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/581) | CLAUDE.md 瘦身 |
| TRK-311 | [#592](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/592) | IaC 掃描第 1 層：Dockerfile（hadolint） |
| TRK-312 | [#593](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/593) | IaC 掃描第 2 層：Helm 模板（kube-linter） |
| TRK-313 | [#594](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/594) | IaC 掃描第 3 層：Helm values 裡的 secret 形狀 |
| TRK-314 | [#595](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/595) | IaC 掃描接上 CI 與 branch protection |
| TRK-315 | [#596](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/596) | IaC 掃描 baseline 與政策收斂 |
| TRK-316 | [#609](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/609) | 租戶日誌查詢（ADR-405 實作 epic） |
| TRK-317 | [#670](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/670) | GitOps 寫入平面強化（epic） |
| TRK-318 | [#671](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/671) | PR 模式寫入的本地 base 過期，共享檔遺失 |
| TRK-319 | [#672](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/672) | GitHub 次要限流 403 沒觸發斷路器 |
| TRK-320 | [#673](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/673) | 寫入鎖的 load shedding 與 context |
| TRK-321 | [#674](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/674) | SSE 重連後同步（SSE 已移除） |
| TRK-322 | [#675](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/675) | 關機時的 SSE 廣播（SSE 已移除） |
| TRK-323 | [#676](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/676) | special file 左移驗證（不做） |
| TRK-324 | [#677](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/677) | 滾動更新期間多個寫者 |
| TRK-325 | [#678](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/678) | 讀寫拆分部署 |
| TRK-326 | [#751](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/751) | 自訂告警的 `for` 併入 recipe_id |
| TRK-327 | [#936](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/936) | raw 模式 forecast 的防抖動地板 |
| TRK-328 | [#964](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/964) | VM parity gate 漏掉惡化的分歧 |
| TRK-329 | [#978](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/978) | 百分比渲染的守門 |
| TRK-330 | [#985](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/985) | `TenantHAReplicasDegraded` 只看到 StatefulSet |
| TRK-331 | [#916](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/916) | `threshold_recommend` 的下界指標 |
| TRK-332 | [#1070](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1070) | SIGKILL 留下的 `.tmp` 清理 |
| TRK-333 | [#1092](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1092) | `slo_burn_rate` recipe |
| TRK-334 | [#1098](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1098) | 路由產生器驗證租戶名字元 |
| TRK-335 | [#1127](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1127) | portal modal 關閉時還原焦點 |
| TRK-336 | [#1185](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1185) | 補齊本地 gate 覆蓋 |
| TRK-337 | [#1189](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1189) | 無法啟用的閾值 key |
| TRK-338 | [#1199](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1199) | kubernetes pack 缺 `metric_group` 導致雙發 |
| TRK-339 | [#1200](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1200) | rule pack 統整治理（epic） |
| TRK-340 | [#1203](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1203) | scrape 選不到平台 target |
| TRK-341 | [#1204](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1204) | 沒人讀的 recording rule |
| TRK-342 | [#1205](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1205) | 平台預設層的 `_custom_alerts` 沒有 schema |
| TRK-343 | [#1211](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1211) | custom 子樹靜默不送達 |
| TRK-344 | [#1218](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1218) | `init_project` 把 `*_critical` 放進 `defaults:` |
| TRK-345 | [#1219](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1219) | Defaults Impact Guard 恆綠 |
| TRK-346 | [#1231](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1231) | `mysql_cpu` 改名 `mysql_threads_running` <!-- retired-key-mention: mysql_cpu --> |
| TRK-347 | [#1233](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1233) | 聯邦撤銷竄改偵測重新驗證（epic） |
| TRK-348 | [#1234](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1234) | 撤銷事件沒進 VictoriaLogs |
| TRK-349 | [#1235](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1235) | gateway 與 reconciler 的 revoked set 解析一致 |
| TRK-350 | [#1236](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1236) | `revoked.txt` 遺失時沒有 log |
| TRK-351 | [#1237](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1237) | reconciler 查詢沒限定來源 |
| TRK-352 | [#1238](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1238) | `FederationRevocationTamperSuspected` 的 `for` 等於對帳間隔 |
| TRK-353 | [#1250](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1250) | `check_scrape_reachability` 誤判 `_up` 後綴 |
| TRK-354 | [#1269](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1269) | 私密 advisory 的發布時機 |
| TRK-355 | [#1273](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1273) | 租戶告警加上 `alert_source: tenant` |
| TRK-356 | [#1292](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1292) | 目錄層繼承的 `_custom_alerts` 不觸發 |
| TRK-357 | [#1322](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1322) | 輪詢抓不到短於一輪的撤銷回復 |
| TRK-358 | [#1366](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1366) | 行尾政策改成 pre-commit hook |
| TRK-359 | [#1439](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1439) | 夜跑改用成對交錯量測（ADR-502） |
| TRK-360 | [#1478](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1478) | 多輪修正收斂協議 |
| TRK-361 | [#1481](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1481) | 跨 agent 的 skill／角色單一來源 |
| TRK-362 | [#1485](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1485) | 完成宣稱與收 review 的規則 |
| TRK-363 | [#1545](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1545) | mtime guard 的 2 秒安全窗（不做） |
| TRK-364 | [#1557](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1557) | `canary_test.go` 的引用釘住原文 |
| TRK-365 | [#1558](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1558) | 引用須逐位元對上來源 |
| TRK-366 | [#1564](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1564) | `converge_status.py` 誤判收斂 |
| TRK-367 | [#1571](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1571) | `bench-paired/v1` 格式分裂 |
| TRK-368 | [#1574](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1574) | 空的審查列用掉輪數上限 |
| TRK-369 | [#1593](https://github.com/vencil/Dynamic-Alerting-Integrations/pull/1593) | 繁中規範的涵蓋範圍 |
| TRK-370 | [#1379](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1379) | 文件命令對 da-tools CLI 的契約閘門 |
| TRK-371 | [#1635](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1635) | bench baseline 看不出是否完整 |
| TRK-372 | [#1623](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1623) | 單一 job 失敗刪掉整夜資料 |
| TRK-373 | [#1731](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1731) | probe summary 的計算有兩份 |
| TRK-374 | [#1732](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1732) | bench-probe-2026-09 的 harness 未入庫 |
| TRK-375 | [#1733](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1733) | probe summary 對壞輸入只有 traceback |
| TRK-376 | [#1734](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1734) | bench-probe 的 `PIPESTATUS` 註解錯誤 |
| TRK-377 | [#1737](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1737) | 把長期記憶搬進 repo |
| TRK-378 | [#1741](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1741) | squash merge 劈開 trailer |
| TRK-379 | [#1746](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1746) | subprocess 測試對 coverage 不可見 |
| TRK-380 | [#1757](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1757) | nested CLAUDE.md 只有 Read 會觸發 |
| TRK-381 | [#1771](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1771) | `bench_wrapper.sh` 的死碼 |
| TRK-382 | [#1845](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1845) | errexit 下讀 `PIPESTATUS` 的守衛 |
| TRK-383 | [#1984](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1984) | 量測沒有專屬測試的 pre-commit 閘門 |
| TRK-384 | [#1987](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1987) | diff lint 把 git 失敗當成沒改檔 |
| TRK-385 | [#1992](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/1992) | `open()` encoding 的兩份判定器 |
| TRK-386 | [#2005](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2005) | `read_text`／`write_text` 沒帶 encoding |
| TRK-387 | [#2014](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2014) | `reword_chain.py` 遺失後續 commit |
| TRK-388 | [#2023](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2023) | 文件新鮮度檢查在 shallow clone 一律回新鮮 |
| TRK-389 | [#2024](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2024) | diff 掃描把反斜線當路徑分隔 |
| TRK-390 | [#2025](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2025) | diff 掃描漏掉改名的檔 |
| TRK-391 | [#2059](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2059) | 刪掉 lint-policy 裡沒人維護的計數 |
| TRK-392 | [#2060](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/2060) | gitops 測試清理時間歇失敗 |

## TRK-201～242：舊 TD／TECH-DEBT

| 舊編號 | TRK | 主題 |
|---|---|---|
| TD-001 | TRK-201 | 早期項目，內容未留存 |
| TD-002 | TRK-202 | 早期項目，內容未留存 |
| TD-003 | TRK-203 | 早期項目，內容未留存 |
| TD-005 | TRK-205 | palette 殘留造成 dark mode 斷層 |
| TD-006 | TRK-206 | 可捲動容器的無障礙問題 |
| TD-007 | TRK-207 | 次要文字色 token 校正（`#475569`） |
| TD-008 | TRK-208 | 表單元素缺 accessible name |
| TD-009 | TRK-209 | 早期項目，內容未留存 |
| TD-010 | TRK-210 | regression registry parser |
| TD-011 | TRK-211 | 執行期無障礙違規 |
| TD-012 | TRK-212 | 執行期無障礙違規 |
| TD-016 | TRK-216 | MetricCard 在 dark mode 出現雙背景 |
| TD-017 | TRK-217 | WatchLoop 測試改用假時鐘 |
| TD-018 | TRK-218 | tenant-api 非同步路徑補測試 |
| TD-019 | TRK-219 | tenant-api WebSocket hub 清理 |
| TD-020 | TRK-220 | axe-core 無障礙 spec 擴充 |
| TD-021 | TRK-221 | `make api-docs` 產生 OpenAPI spec |
| TD-022 | TRK-222 | schemathesis 契約測試 |
| TD-024 | TRK-224 | 測試以 `pollUntilTerminal` 取代固定 sleep |
| TD-026 | TRK-226 | Go race detector 夜跑 |
| TD-028 | TRK-228 | `/api/v1/me` 的空陣列與 null |
| TD-029 | TRK-229 | 內容未留存 |
| TD-030 | TRK-230 | portal 改用 ESM build 與 Vitest。子項：a 基礎、b 第一批遷移、c 共用元件、e cicd-setup-wizard、f `AlertPreviewTab` 與 `glossary.jsx`、z 移除 jsx-loader |
| TD-031 | TRK-231 | 內容未留存 |
| TD-032 | TRK-232 | portal E2E 覆蓋。子項：a bundle 大小 lint、b wizard 產生器測試、c 告警工具、d 遷移工具、e 除錯 |
| TD-033 | TRK-233 | ESM dist 重建後載入順序壞掉 |
| TD-034 | TRK-234 | 與 TRK-233 配對：把規則寫成 lint |
| TD-035 | TRK-235 | 多餘的 `skipA11y: true` |
| TD-036 | TRK-236 | 擋 `const X = window.__X;` 的 hook（併入 TRK-237） |
| TD-037 | TRK-237 | 擋沒有 fallback 的 module 層 `window.__X` 讀取 |
| TD-038 | TRK-238 | visual regression baseline 擴充 |
| TD-039 | TRK-239 | `check_skip_a11y_justification.py`：skipA11y 要有理由 |
| TD-040 | TRK-240 | `// skipA11y: TD-040` 的理由編號 |
| TD-042 | TRK-242 | portal 原始碼從 `docs/` 搬到 `tools/portal/` |

## TRK-101～104：舊 REG

| 舊編號 | TRK | 主題 |
|---|---|---|
| REG-001 | TRK-101 | 保留號，沒有實際登錄過 |
| REG-003 | TRK-103 | 互動版 changelog 頁缺舊版時間軸（該頁已刪除） |
| REG-004 | TRK-104 | portal 部署在子路徑時，`href="/foo"` 會 404；由 `assertNoAbsoluteRootHrefs` 擋 |

## TRK-001～018：舊 HA

| 舊編號 | TRK | 主題 |
|---|---|---|
| HA-1 | TRK-001 | `check_noqa_hygiene.py`：檢查多餘的 noqa |
| HA-2 | TRK-002 | `make test-impact`：只跑受影響的測試 |
| HA-3 | TRK-003 | CI 跑 pre-commit hook |
| HA-4 | TRK-004 | lint 工具的反例測試 |
| HA-5 | TRK-005 | 測試隔離驗證 |
| HA-6 | TRK-006 | skip 數量上限 |
| HA-7 | TRK-007 | 補齊 lint 工具的測試 |
| HA-8 | TRK-008 | CI 排除的測試文件化 |
| HA-9 | TRK-009 | coverage 來源一致 |
| HA-10 | TRK-010 | flaky 測試重試政策（`flaky-tests.yaml`、`ci_flake_retry.py`） |
| HA-11 | TRK-011 | 注入假時鐘，去掉 Go 測試對真實時間的依賴 |
| HA-12 | TRK-012 | 內部連結檔名檢查 |
| HA-13 | TRK-013 | spoke 文件新鮮度 |
| HA-14 | TRK-014 | FUSE 側 git 寫入防護 |
| HA-15 | TRK-015 | session 起手的 PATH 檢查 |
| HA-16 | TRK-016 | CHANGELOG 計數檢查 |
| HA-17 | TRK-017 | 長命令 watchdog |
| HA-18 | TRK-018 | 測試策略還債 |
