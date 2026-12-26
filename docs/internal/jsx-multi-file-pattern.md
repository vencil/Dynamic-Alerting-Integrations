---
title: "JSX 多檔寫法 (JSX Multi-File Pattern)"
tags: [documentation, internal, portal]
audience: [maintainers, ai-agent]
version: v2.9.0
verified-at-version: v2.9.0
lang: zh
---

# JSX 多檔寫法 (JSX Multi-File Pattern)

`tools/portal/src/interactive/tools/` 的工具長到該拆檔時看這頁：怎麼拆、檔案之間怎麼引用、改完怎麼確認。

單檔超過 1500 行時 lint 會提醒，超過 2500 行會擋（`check_jsx_linecount.py`，只看 `.jsx`）。

## 怎麼拆

工具本身留在原檔，負責組裝；其他拆進同名目錄：

```text
tools/portal/src/interactive/tools/
  foo.jsx            ← 組裝，export default
  foo/
    fixtures/        ← 靜態資料
    utils/           ← 純函式
    hooks/           ← 自訂 React hook
    components/      ← 元件（.jsx）
    views/           ← 整頁的替代畫面，例如載入中、錯誤（.jsx）
```

檔案之間用一般的 ESM import：

```js
// foo/utils/calc.js：先宣告，在檔尾 export 一次
function computeEstimates(input) { /* … */ }
export { computeEstimates };
```

```js
// foo.jsx
import { computeEstimates } from './foo/utils/calc.js';
import { FooBar } from './foo/components/FooBar.jsx';

export default function Foo() { /* … */ }
```

多個工具共用的放 `_common/`，用同樣的方式 import。先看 [`_common/README.md`](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/tools/portal/src/interactive/tools/_common/README.md) 有沒有現成的。

## 規則與檢查

| 規則 | 誰檢查 |
|---|---|
| 工具用 `export default`；其他符號在檔尾用一個 `export { A, B };`，不寫 `export function`、`export const` | `check_jsx_loader_compat.py` |
| 套件只能 import `react` 與 `lucide-react`，其他一律相對路徑 | 同上 |
| 模組層不讀 `window.__X`（見下一節） | `check_window_x_no_fallback.py` |
| 能被 build 用的 esbuild 解析 | `lint_jsx_syntax.py`，要先 `make portal-deps` |
| `docs/assets/dist/` 是 build 產物，不進 git | `tests/lint/test_portal_dist_not_tracked.py` |

有些舊檔的 frontmatter 還有 `dependencies:`，build 時會被拿掉，沒有作用。新檔不要寫。

檔名用 kebab-case，符號照類型命名：

| 類型 | 命名 | 例子 |
|---|---|---|
| 靜態資料 | `SCREAMING_SNAKE` | `demo-tenants.js` → `DEMO_TENANTS` |
| 純函式 | 一檔可以有多個 | `yaml-generators.js` → `generateMaintenanceYaml` 等 |
| hook、元件、畫面 | 檔名就是符號名 | `useFoo.js`、`FooBar.jsx` |

## 會踩的坑

### chunk 順序不能依賴全域變數

- **症狀**：`Cannot destructure property … undefined`，或工具頁空白。單獨測改到的工具可能是好的，壞的是別的工具。
- **原因**：build 開了 `splitting: true`，會把共用程式切成多個 chunk。只有 import 關係能保證先後；從 `window` 讀值的 chunk 可能先執行。
- **做法**：跨檔資料一律 import，寫法見 [`dev-rules.md` §S6](dev-rules.md)。不要在 `tools/portal/build.mjs` 用 `define` 或 `inject` 提供全域 React：`define` 會把變數改寫成讀全域值，有同樣的順序問題；`inject` 會連 React 自己的程式一起改到，造成循環 import。

### hook 要在提早 return 之前呼叫

把 `useState`、`useEffect`、`useRef` 抽成自訂 hook 後，要在 `if (loading) return …` 之前無條件呼叫。否則前後兩次 render 的 hook 數不同，React 丟 error #310，整頁空白。

## Build & verify loop

1. `make test-portal`：Vitest 單元測試。
2. `make test-e2e ARGS="<spec>"`：改到畫面行為時跑相關的 spec，它會先重建 dist。改到 `_common/` 或 import 關係時跑整套，因為所有 chunk 都會重排。
3. 要用瀏覽器看，先 `make portal-build`。只提交原始碼，dist 由各個使用端自己建。
