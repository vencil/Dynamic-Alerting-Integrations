---
section: Changed
topic: ci
issues: [5052]
created: 2026-12-20T17:19:19+00:00
---
- **Python Tests 依實測耗時分片（[#5052](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/5052)）**：新的 `Python Tests — plan` job 讀 main 上最近一次成功 push run 的 `pytest-timings` artifact（各測試檔秒數，不進 repo），四個分片改以「整個檔、最重的先放到最輕的片」分配；拿不到 artifact（第一次、過期、fork PR 的 token 讀不到 actions）時寫 `{}` 並發 warning，各片照舊以 nodeid 的 crc32 分配。main 的 push run 由 `Python Tests` gate 合併各片耗時後上傳。分片內的 pytest 改用 `--dist worksteal`。測試的收集期不再把同一批 `scripts/tools` 檔重複解析多次。
