---
title: "tools/portal — portal 工具的原始碼"
audience: [contributors, ai-agent]
lang: zh
---

# tools/portal — portal 工具的原始碼

> 互動工具都在這裡寫（React、JSX），由 esbuild 打包到 `docs/assets/dist/`。部署見 [`components/da-portal`](../../components/da-portal/README.md)。

## 開始

```bash
cd tools/portal && npm ci     # 第一次
make serve-docs               # 在 repo 根目錄；build 後啟動本機網站
make portal-build-watch       # 改檔自動重新 build
make test-portal              # 單元測試
make lint-portal              # lint 與死碼檢查
```

⚠️ watch 模式不會因為只改了元件旁的 `.css` 或 `src/pages/` 而重新 build，改了要自己跑 `make portal-build`。

## 新增一個工具

1. 在 `src/interactive/tools/<name>.jsx` 寫元件，用 `export default`。
2. 在 [`docs/assets/tool-registry.yaml`](../../docs/assets/tool-registry.yaml) 加一筆：`key`、`file`（從 repo 根目錄起算）、標題與對象。元件不自己畫頁面時加 `shell: centered`。
3. 在 `tests/<Component>.test.tsx` 寫單元測試，在 [`tests/e2e/`](../../tests/e2e/README.md) 加一支頁面測試。

registry 是唯一的工具清單，build、首頁與 loader 都讀它。工具大到要拆檔時，見[多檔工具的寫法](../../docs/internal/jsx-multi-file-pattern.md)。

## 檔案在哪

| 路徑 | 內容 |
|---|---|
| `src/interactive/tools/` | 各工具；共用的在 [`_common/`](src/interactive/tools/_common/README.md) |
| `src/getting-started/wizard.jsx` | 入門精靈 |
| `src/pages/` | 首頁與 `jsx-loader.html` 的 script 與樣式，原樣複製，不打包 |
| `entries/mount-tool.jsx` | 每個工具的外框：錯誤處理與選用的頁面殼 |
| `build.mjs` | 整個 build 流程 |
| `tests/` | Vitest 單元測試 |

## 會讓 build 或 CI 失敗的事

- **頁面上寫 inline script 或 style**：CSP 不允許。放進 `src/pages/` 的檔案。
- **用了沒有對應 CSS 的 class**：既有的例外記在 `tailwind-baseline.json`，只能減少。數量降了要更新，執行 `node build.mjs --tailwind-baseline`。背景見 [ADR-500](../../docs/adr/500-portal-styles-use-only-design-tokens-and-only-data-theme-themes.md)。
- **把 `docs/assets/dist/` commit 進 git**：它是 build 產物，每個使用它的地方都自己 build。合併舊分支後用 `git ls-files docs/assets/dist` 檢查有沒有被帶回來。
- **沒有人用的檔案或 export**：直接刪掉。確定要留的寫進 `dead-code-allowlist.json` 並附 `reason`。只被測試用到的也算。
- **bundle 太大**：`make portal-bundle-budget` 可先在本機檢查。

## 除錯已出貨的版本

出貨的檔案不含 source map（v2.9.0 與更早的版本例外：本來就帶 `.map`，也沒有下面的旗標）。切到那個版本的 tag 後執行：

```bash
cd tools/portal && npm ci && node build.mjs --sourcemap
```

產生的 `.map` 可在瀏覽器的 DevTools 手動載入，行列號與出貨版相同。
