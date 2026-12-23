---
section: Fixed
topic: tenant-api
issues: [4866]
created: 2026-12-15T16:13:28+00:00
---
- **群組紀錄裡不合法與重複的成員改在讀取時清掉，移除成員的路由收 id 不合現行格式的既有成員（tenant-api；[#4866](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4866)）**：讀取 `_groups.yaml` 紀錄時，每個成員以讀取租戶時的 id 規則判讀（不含路徑分隔符與 `..`、不指向保留控制檔的單純檔名，且不重複）；`../x`、`_defaults`、空字串或第二次出現的同一租戶會被丟掉，每丟一個記一行 WARN 日誌（群組 id、成員、位置、理由），重複的成員保留第一次出現的那個。不另做遷移：下一次寫入群組紀錄時存回的就是清理後的版本。以前這種成員（較舊版本寫入、手改 ConfigMap 或原樣匯入的 conf.d 檔）既無法單獨移除，也讓只擁有其餘成員的人刪不掉群組；現在刪除群組只需要對剩下的合法成員有寫入權。全部成員都不合法的群組會變成空群組，只有不受範圍限制的平台管理者看得到、能刪除。id 不合現行格式（[ADR-202](docs/adr/202-single-source-for-the-legal-tenant-id-character-set.md)，例如 `Team_A`）或為保留名 `batch` 的成員不會被丟掉：這種租戶可能真的存在，讀得到它的人照樣看得到群組，刪除群組照樣要求對它有寫入權。`DELETE /api/v1/groups/{id}/members/{tenant}` 改以讀取規則判讀 `{tenant}`，對該租戶有寫入權的人可以把這種成員移除；`PUT` 加入成員仍照寫入規則，這種 id 回 400。
