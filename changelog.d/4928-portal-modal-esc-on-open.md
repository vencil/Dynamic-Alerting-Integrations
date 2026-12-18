---
section: Fixed
topic: portal
issues: [4928]
created: 2026-12-17T18:48:43+00:00
---
- **Portal 的 modal 一出現就能用 Esc 關閉、焦點已在裡面（portal；[#4928](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4928)）**：共用的 `useModalFocusTrap` 原本在 passive effect 裡移焦點、掛 Esc／Tab 監聽；modal 從 lazy chunk 載入時，React 在畫面出現後的下一個 task 才跑這段，中間按 Esc 沒有反應，焦點也還在外面（Tenant Manager 批次對話框的 Vitest 測試因此約 2.5% 失敗，main 上重複 240 次失敗 6 次）。改在 layout effect 裡做，與畫面出現同一個 commit 生效；關閉時把焦點還給觸發按鈕改在 passive cleanup 進行，否則會被 React 在 commit 後的焦點還原蓋掉。兩者都只隨開／關切換（拆成兩個 effect 後，若隨 modal 類型的值切換，切換時焦點會被拉出 modal，因此不這樣做）。新增一支在 act() 之外渲染、DOM 一出現就送 Esc 的測試，舊寫法必紅；批次對話框測試改為等焦點進入對話框才送 Esc。Esc 呼叫的關閉 callback 改從 ref 讀最新一次 render 傳入的那個：監聽每次打開只掛一次，呼叫端若傳行內箭頭函式，原本會呼叫到打開那次 render 的舊函式。修改後重複 240 次失敗 0 次。
