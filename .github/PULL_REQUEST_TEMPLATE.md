<!-- 這份說明會原樣成為 main 上的 commit 內文：送出前把這些註解刪掉。 -->

## Summary

<!-- ≤ 3 行：改了什麼、為什麼。過程敘事（第一次怎麼錯、後來怎麼改）進 commit body，不進這裡。 -->

## Evidence

<!-- 每一句「通過／乾淨／修好／綠」配一個區塊：`$ 指令` 一行，接該次實際輸出節錄（≤ 8 行，不含 `$` 那行與 fence；含 rc 或 pass/fail 那行）。指令必須在本 PR 的 head 上跑過。數字要附產生它的指令。自審（把修法還原、看哪支測試轉紅）的結果也寫在這裡。 -->

## Not verified

<!-- 沒跑的宣稱各列一行 `[未驗] <宣稱>`，跑不了的補一句擋住它的那件事，不寫辯解；全部驗過就寫「無」。「量不到」與「量了沒事」必須分得開。 -->

## Refs

<!-- `Refs: #N`。不用 closing 動詞（Close(s) / Fix(es) / Resolve(s)），它們會自動關票。
     回歸測試的 intentional-break 驗法見 vibe-subagent-review；lint 擋下的合法用法寫進 `lint-exemptions.toml`（docs/internal/lint-policy.md §5）；portal ESLint ratchet 的豁免指令記在 `tools/portal/eslint-directive-baseline.json`（`make eslint-suppressions` 重生）；PR 描述不放行任何 lint。 -->
