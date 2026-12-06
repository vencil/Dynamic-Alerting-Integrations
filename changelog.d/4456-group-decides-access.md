---
section: Changed
topic: tools
issues: [4456]
created: 2026-12-02T14:59:43+00:00
---
- **⚠️ `write_repo_artifact` 的原子替換不再悄悄改變決定讀取權的群組（[#4456](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4456)）**：原本擁有者相符時一律替換，新檔群組可能變成執行者的 egid 或 setgid 目錄的群組（群組設不回去時；或原檔群組就是自己的 egid、根本沒試 fchown 時），而權限位照舊保留；0640 這類 mode 因此讓同群組的其他使用者多了或少了讀取權（實測 uid 1001 由讀不到變讀得到）。現在以 `fstat` 量暫存檔實際的群組：與原檔不同就先 fchown 交回（原本只在擁有者不同或原檔群組不等於 egid 時才試，setgid 目錄因此被漏掉），交回後仍不同、且 mode 的群組位與其他人不同時，改為就地寫入並印 WARN（失去該次寫入的原子性）。0644／0755／0600 等群組位與其他人相同的寫入照舊原子替換；`atomic_only` 照舊替換。rc 不變。userns 內兩個不同的未對映群組都顯示為 overflow gid，無法分辨。
