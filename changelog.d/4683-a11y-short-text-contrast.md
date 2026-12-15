---
section: Changed
topic: portal
issues: [4683]
created: 2026-12-15T19:38:22+00:00
---
- **深色主題與 200% 縮放的 axe 掃描，把只有一個字元的文字對比不足也當成失敗（da-portal；[#4683](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4683)）**：axe-core 對只有一個可見字元的文字（例如數值「5」）即使量到對比不足，也只歸為「無法判定」而不列為違規，原本的檢查只看違規，所以這類情形會通過；現在只要 axe 量得到前景與背景色、對比低於門檻，就列出實際對比值並讓測試失敗，背景圖、漸層等量不到的情形不算。起因是飽和的 error／warning token 經 JSX prop 傳到別的元件當文字色時，ESLint 規則 `da/no-saturated-text-token` 追不到，這類錯誤改由這支執行期掃描把關。限制：只涵蓋該掃描列出的工具與掃描當下的狀態；深色主題下飽和 token 與 `-text` 是同一個顏色，這類錯誤只會在淺色的 200% 縮放那組被抓到。
