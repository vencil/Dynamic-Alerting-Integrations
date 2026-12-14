---
section: Fixed
topic: tools
issues: [4570]
created: 2026-12-13T21:40:00+00:00
---
- **規則產生器的 `--root` 連 threshold registry 也讀那棵樹（[#4570](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/4570)）**：`_lib_exporter_presence.py` 與 `_lib_partition_owner.py` 的 `--root` 原本只換「改寫哪棵樹的規則包」，presence 表一律讀本工作樹的 `rule-packs/threshold-registry.yaml`，所以對另一棵樹生成時，寫進那棵樹的 presence selector 是本樹的。現在兩者都讀 `--root` 底下的 registry，它和規則包一樣是呼叫端的輸入：不存在、是 FIFO、不是 YAML、鍵重複、不是 mapping 或沒有任何 `presence:` 時一律 exit 2、一行點名該檔，不寫任何規則包（空的 presence 表過去會寫出空白 expr 而 rc 0）。
