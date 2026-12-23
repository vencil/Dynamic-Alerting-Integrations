---
title: "Portal Build & Test"
purpose: |
  ES modules build pipeline + Vitest unit-test harness for portal JSX tools:
  every tool is bundled by esbuild into docs/assets/dist/ and loaded by the
  browser as a module, with no in-browser transpile.
audience: [contributors, ai-agent]
lang: zh
---

# Portal Build & Test

## 怎麼用

```bash
# 一次安裝（首次）
cd tools/portal && npm ci

# Build every tool in docs/assets/tool-registry.yaml into docs/assets/dist/
make portal-build

# Watch mode (dev iteration)
make portal-build-watch

# Run Vitest unit tests
make test-portal
```

`make portal-build` 也產生 `docs/assets/dist/tailwind.css`，並檢查交給 `className` 的 class 都有 CSS（[ADR-500](../../docs/adr/500-portal-styles-use-only-design-tokens-and-only-data-theme-themes.md)）。追不到的值與沒有 CSS 的 class 逐檔記在 `tailwind-baseline.json`、只能減少；計數降了、build 要你調低 baseline 時，跑 `cd tools/portal && node build.mjs --tailwind-baseline`。watch 模式下檢查失敗只印錯誤，dist 裡留著上一次的 CSS。元件旁同名的 `.css`（`Foo.jsx` → `Foo.css`）會接在 `tailwind.css` 後面；它不是 import，watch 模式不會因為只改它而重建，改了要重 build。

source map（`*.js.map`）只有 watch 模式與 `node build.mjs --sourcemap` 會產生。da-portal 映像與 Pages 部署出貨的是 `npm run build`（`make portal-build` 跑的也是它），不寫 map，也會清掉 watch 留下的舊 map。要除錯某個已出貨的版本，checkout 它的 tag 後跑 `cd tools/portal && npm ci && node build.mjs --sourcemap`（這個旗標從 #4868 起才有；更早的版本出貨時本來就附 map）：map 另存、不在 bundle 裡留 `sourceMappingURL`，.js 除了 chunk 檔名的 8 碼雜湊外與出貨版相同，出貨版堆疊的行列號可直接對照，map 要在 DevTools 手動載入。Portal Tests 在 build 後以 `tests/shared/test_portal_no_source_maps.py` 檢查產物裡沒有 map 檔、也沒有 `sourceMappingURL`（[#4868](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4868)）。

## 結構

| 路徑 | 內容 |
|---|---|
| `package.json`／`package-lock.json` | esbuild、Vitest、React Testing Library 等依賴（釘版） |
| `build.mjs`（＋ `esbuild-shared.mjs`、`tailwind-build.mjs`） | build：剝掉 JSX 的 YAML front matter、為 `docs/assets/tool-registry.yaml` 的每個工具 bundle 一份、產 `tailwind.css`（含元件旁同名的 `.css`）與 `tool-registry.json`、複製 `src/pages/` 的頁面 script 與樣式；輸出裡有執行期建立 `<style>` 就失敗 |
| `registry-entries.mjs` | 讀 registry，為每個工具產生 build entry |
| `entries/mount-tool.jsx` | 每個產生出來的 entry 都呼叫它（ErrorBoundary ＋ 選用的頁面殼） |
| `vitest.config.ts`、`test-setup.ts` | Vitest 設定（jsdom、front matter 剝除）與全域 mock |
| `src/interactive/tools/` | 各工具的 JSX 原始碼；共用模組在 `_common/`（見其 [README](src/interactive/tools/_common/README.md)） |
| `src/getting-started/wizard.jsx` | 入門精靈 |
| `src/pages/` | Hub 首頁與 `jsx-loader.html` 的頁面 script 與樣式：每個 `.js` 對應頁面上的一個 `<script src>`、每個 `.css` 對應一個 `<link rel="stylesheet">`，build 原樣複製成 `dist/page-<名稱>.js`／`.css`（只先解析一次，語法錯誤就讓 build 失敗），不打包、不轉譯。頁面上不寫 inline script 與 inline style，CSP 因此不需要 `'unsafe-inline'`；`tests/shared/test_portal_no_inline_script.py` 守著頁面沒有 inline script、`on*` 屬性、`javascript:` 網址、`<style>` 與 `style=` 屬性，且每個檔恰好被一個頁面載入（[#4984](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4984)）。改了要重 build（watch 模式只在啟動時複製一次） |
| `tests/` | Vitest spec |

build 產物寫到 `docs/assets/dist/`（gitignored，[#3738](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3738)）；Hub 首頁 `docs/interactive/index.html` 是真的文件頁，留在 `docs/`。

## 誰消費 `docs/assets/dist/`：各自 build

dist 是 build 產物、不在 git 裡，每個消費端都在用之前自己從這棵樹 build（[#3738](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/3738)）：

| 消費端 | 在哪裡 build |
|---|---|
| GitHub Pages（`mkdocs-deploy.yaml`） | `mkdocs build` 前 `npm ci` + `npm run build`；`on.push.paths` 含 `tools/portal/**` |
| da-portal image（`components/da-portal/Dockerfile`） | `portal-build` stage（`node` 映像、`--platform=$BUILDPLATFORM`、釘 digest），最終 stage `COPY --from=portal-build` |
| Smoke Tests（`ci.yml` `smoke-tests-run`）、`visual-baseline.yaml` | 起 server 之前 build |
| 本機 `make serve-docs` / `test-e2e*` / `portal-bundle-budget` | 依賴 `portal-build` target |

守衛：`tests/ops/test_portal_dist_consumers_build.py`。`lint_tool_consistency.py` 判斷「某個 bundle 存不存在」讀的是 `docs/assets/tool-registry.yaml`（build 為每個 key 產生 bundle），不是 dist 目錄。

dist **不 commit 進 git**（`.gitignore` 蓋住；守衛 `tests/lint/test_portal_dist_not_tracked.py`）。拉到 #3738 之後工作樹就沒有 `docs/assets/dist/`（既有 clone checkout 過去也會被刪；本機重 build 過、還沒 commit 的 dist 會讓 `git pull` 中止，先 `git restore docs/assets/dist`）。舊分支 rebase／merge 完跑 `git ls-files docs/assets/dist`，有輸出就 `git rm -r --cached docs/assets/dist`（只新增 chunk 的 commit 不會衝突、會把它悄悄帶回）。要在本機直接開 `docs/` 底下的互動工具，先 `make portal-build`（`make serve-docs`／`test-e2e*` 會自己跑）。CI 的 Portal Tests 仍跑 `npm run build`＋bundle size budget＋Vitest，量的是當次 build 的產物。

## 為什麼 esbuild

- **Zero dev-server complexity**：`python -m http.server` 已經夠用，不需要 Vite dev server overhead
- **Deterministic output paths**：`docs/assets/dist/<entry>.js`，CI 重現性
- **One file**：整個 build 流程都在 `build.mjs` 這一支裡，讀完即可掌握
- **Fast cold builds**：完整重建以秒計，watch 模式下增量重建幾乎即時

## 為什麼 Vitest（不是 Jest / RTL only）

- **Native ESM support**：與 esbuild 對齊
- **Vite plugin ecosystem**：複用 `@vitejs/plugin-react` + 自訂 frontmatter strip
- **Watch mode**：開發時 instant feedback
- **jsdom + globals**：與 RTL 標準組合

## 加一個工具

`docs/assets/tool-registry.yaml` 是唯一的工具清單：build 為每筆產生 entry（`dist/<key>.js`），Hub 與 loader 讀 build 寫出的 `dist/tool-registry.json`。

1. 在 `tools/portal/src/interactive/tools/<name>.jsx` 寫工具（用 ESM `export default`）
2. 在 registry 加一筆：`key`、`file:`（相對 repo 根，須在 `tools/portal/src/` 之下）、title / audience 等；元件不自己畫頁面時加 `shell: centered`（可用值見 `entries/mount-tool.jsx` 的 `SHELLS`）
3. （可選）寫 Vitest 測試在 `tools/portal/tests/<Component>.test.tsx`

## 死碼棘輪（knip）

`node tools/portal/scripts/dead-code-check.mjs`（pre-commit `portal-dead-code`，CI Lint job 與 `make lint-portal` 都跑）以 `package.json` 釘版的 knip 掃 `src/` 與 `entries/`：入口是 registry 每筆的 `file:` 加 `entries/mount-tool.jsx`，Vitest spec 只算消費端。工具檔是入口，所以它的 export 算公開介面，不會被報成 test-only。原始檔開頭的 YAML front matter knip 解析不了，所以腳本先複製一份鏡像樹、照 build 的方式剝掉（換成等行數空行，行號不變）再跑。

分兩類回報：`unused-*` 是連測試都沒用到；`test-only-*` 是只被測試用到。結果要與 `dead-code-allowlist.json` 完全一致——多出一項（新死碼）或 allowlist 有一條 knip 已不再回報（殘留）都會 exit 1，所以清單只減不增。新死碼就刪掉；確定是刻意的測試 seam 才加一條並寫 `reason`。`--list` 印出目前全部發現（allowlist 的形狀）。knip 看不到變數路徑的動態 `import(MOD)`，那類只被 drift 測試讀的 export 會被報成 `unused-export`，要在 `reason` 註明。

## 相關

- 工具 metadata 與 Hub 清單：[`docs/assets/tool-registry.yaml`](../../docs/assets/tool-registry.yaml)
- 多檔工具的寫法：[`docs/internal/jsx-multi-file-pattern.md`](../../docs/internal/jsx-multi-file-pattern.md)
- 映像與部署：[`components/da-portal/README.md`](../../components/da-portal/README.md)
