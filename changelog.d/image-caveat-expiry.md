---
section: Added
topic: docs
issues: []
created: 2026-09-28T10:30:00+08:00
---
- **「已發布的映像還是舊行為」的註記會隨版本到期**：文件合併後就公開，映像要等下一次發布，兩者不一致的地方以 `<!-- image-caveat: vX.Y.Z -->` 標記。新增 `image-caveat-check`（pre-commit）：標記的版號不是最新已發布版時失敗；發布的 Plan 更嚴，只要還有任何標記就停下，發版前必須把這些註記全部拿掉或改寫。用了「vX.Y.Z 映像」「vX.Y.Z 的 da-tools 映像」「the image you have」這類句型卻沒有標記的段落也會擋下。釘版的映像參照由發布時蓋上版號。
