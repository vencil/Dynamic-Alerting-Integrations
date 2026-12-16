---
section: Fixed
topic: ci
issues: [4867]
created: 2026-12-15T16:34:00+00:00
---
- **portal 資產出貨檢查改用 HTML tokenizer 讀頁面的標籤（lint；[#4867](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4867)）**：`portal-asset-shipping-check` 原本用 regex 讀 `<link>`／`<script>`／`<img>`，`data-href=` 寫在 `href` 前、其他屬性值裡有 `>`、值前後有空白、實體或百分比編碼、`<base href>` 都會讀錯或漏讀，而且漏讀時靜默放行；現在另以 Python 標準函式庫的 `html.parser` 讀一次，與原本逐字讀的結果取聯集，並涵蓋 `<iframe>`、`<object data>`、`<source>` 等會載入資源的元素；`<script>` 內容，以及下列瀏覽器會執行或當文件渲染的屬性值（`on…` 事件、`srcdoc`、連結、表單等屬性裡的 `javascript:` 網址、SVG 動畫設定的值）也照解碼後的字串再讀一次；`title`、`alt`、`data-*` 這類屬性裡用實體寫的標記是文字，不算載入。tokenizer 斷註解的位置與 HTML 標準不同的 Python 版本（實測 3.11、3.12.3、3.14.6；repo 釘的 3.14.10 合格）會被事前探測擋下，以呼叫端錯誤（exit 2）結束，不會靜默少讀。URL 依瀏覽器實際送出的請求解讀（去掉前後控制字元與內部換行、反斜線視同斜線、去掉 query 與 fragment、解百分比編碼、合併連續斜線），`<base href>` 的路徑目錄也列為解析基準（指向別的 host 也算，寧可多查）；`docs/assets/` 子目錄的頁面也納入掃描。共用同一個讀取器的 bundle 大小檢查與 codename 守衛一併受惠。HTML 註解裡的標籤仍算載入點（寧可多查）。CSS 的 `url(…)`（`style` 屬性、`<style>`、樣式表）與 `srcset` 仍不讀。
