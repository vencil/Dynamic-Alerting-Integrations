---
section: Changed
topic: federation
issues: [1234, 4483]
breaking: false
created: 2027-01-01T12:00:00+00:00
---
- **`helm/federation-reconciler` 與 `helm/vector` 的預設映像改成 v2027.1.0**：撤銷對帳的 chart 用預設值就起得來，不用再自己帶 `image.tag`。`helm/vector` 開啟 `logProjection` 時，也不用再填 `logProjection.generator.image.tag`；自己設過的版號照舊生效。
