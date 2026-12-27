---
title: "Federation 簽章金鑰輪替 Runbook"
tags: [internal, runbook, federation, security]
audience: [platform-engineer, sre]
version: v2.9.0
lang: zh
---

# Federation 簽章金鑰輪替 Runbook

產生、輪替或緊急汰換聯邦 token 的簽章金鑰。tenant-api 用 RS256 私鑰簽 token，federation-gateway 用對應的公鑰驗章（[ADR-404 §Token](../adr/404-tenants-pull-their-own-metrics-back.md)）。

| 情境 | 跳到 |
|---|---|
| 第一次啟用 federation | [§1](#1-首次-bootstrap) |
| 例行換鑰，租戶不能中斷 | [§2](#2-計畫性輪替grace-period-overlap) |
| **私鑰可能外洩** | [§3](#3-緊急汰換私鑰疑似外洩) |

## 先知道

工具是 `da-tools fed-key`，一次產出兩樣東西：

| 產物 | 給誰 | 機密嗎 |
|---|---|---|
| 私鑰 PEM，包成 Secret manifest，寫到 stdout | tenant-api（`--federation-key`） | **是** |
| 公鑰 JWKS，寫到 `--jwks-out`（預設 `./federation-jwks.json`） | federation-gateway（`jwt.jwks`） | 否，可進 git 或 Helm values |

- **私鑰存檔一律用 `( umask 077 && … > file )`**。`>` 建檔的權限看 shell umask，常是全機器可讀的 `0644`；這樣寫才會一建檔就是 `0600`。套用後立刻刪檔。
- stdout 是終端機時 `fed-key` 會拒絕執行，避免私鑰印在畫面上，所以一定要接 pipe 或重導向。
- **`--namespace` 要填 tenant-api 所在的 namespace**：pod 只掛得到自己 namespace 的 Secret。以下用標準安裝的 `tenant-api`；用 `kubectl get deploy -A -l app.kubernetes.io/name=tenant-api` 確認你的。
- **用映像跑時要掛一個寫得進去的目錄**，JWKS 才留得下來：`docker run --rm -u "$(id -u)" -v "$PWD:/work" -w /work ghcr.io/vencil/da-tools:<版本> fed-key …`。v2.9.0 及更早的映像缺 `openssl`，`fed-key` 一定失敗；改在 repo checkout 裡跑 `python3 scripts/tools/ops/federation_keygen.py`，參數相同。
- 每把公鑰的 `kid` 是它的指紋，gateway 用 `kid` 選鑰。JWKS 裡放多把鑰不會變慢，留著舊鑰也無害。

## 1. 首次 bootstrap

```sh
da-tools fed-key --namespace tenant-api | kubectl apply -f -
```

1. 私鑰直接進 Secret `tenant-federation-signing-key`，不落地。
2. 把 `./federation-jwks.json` 的內容設成 federation-gateway chart 的 `jwt.jwks`，`helm upgrade` gateway。
3. `helm upgrade` tenant-api 並啟用 `federation.enabled`；gateway 不在同一個 namespace 時（標準安裝在 `monitoring`），一併把 `federation.store.namespace` 設成 gateway 的 namespace，否則撤銷清單到不了 gateway。chart 會掛載該 Secret，並以環境變數 `TA_FEDERATION_KEY` 傳入。`kubectl exec` 起的 `tenant-api state restore` 也讀得到它。
4. 平台已經有租戶時，tenant-api 這時會拒絕啟動（還沒有 AccountID 帳本）：照 [tenant-api 維運操作](https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main/components/tenant-api/OPERATIONS.md#已有租戶的平台第一次啟用-federation) 用 `tenant-api state init-registry` 建立。

## 2. 計畫性輪替（grace-period overlap）

指標與日誌各裝了一份 gateway 時，本頁每個更新與確認 gateway 的步驟，兩份都要做（日誌那份的 Deployment 是你設的 `fullnameOverride`，例如 `federation-gateway-logs`）。

⚠️ **gateway 必須先認得新公鑰，tenant-api 才能開始用新私鑰簽。** 順序顛倒，新 token 會一律被回 `401`。所以這裡不能用 `| kubectl apply` 一行做完，私鑰要先存檔、最後才套用。

1. **產新鑰，併入現有 JWKS**：

   ```sh
   ( umask 077 && da-tools fed-key --namespace tenant-api \
       --rotate --existing-jwks federation-jwks.json \
       --jwks-out federation-jwks.json > new-signing-key.secret.yaml )
   ```

   現在 `federation-jwks.json` 有新舊兩把公鑰。
2. **先更新 gateway**：把合併後的 JWKS 設進 `jwt.jwks`，`helm upgrade` gateway。之後兩把鑰簽的 token 都收。
3. **等 gateway 全部換完**，用指令確認，不要用看的：

   ```sh
   kubectl rollout status deployment/federation-gateway -n monitoring
   ```

   回 0 才往下。舊 pod 收尾時還會接一小段請求（上限是 chart 的 `terminationGracePeriodSeconds`，預設 45 秒）；太早換私鑰，新 token 打到舊 pod 會被回 `401`，所以再等到只剩新 pod：

   ```sh
   kubectl get pod -n monitoring -l app.kubernetes.io/name=federation-gateway
   ```
4. **套用新私鑰，重啟 tenant-api**：

   ```sh
   kubectl apply -f new-signing-key.secret.yaml
   kubectl rollout restart deployment/tenant-api -n tenant-api
   rm new-signing-key.secret.yaml
   ```

5. 舊 token 在 4 小時效期內仍然有效，不用處理。
6. （可選）超過 4 小時後，把舊公鑰從 JWKS 的 `keys[]` 移除，再 `helm upgrade` gateway。只是整潔，不做也沒關係。

**中止**：第 4 步之前隨時可以停手，gateway 多認一把公鑰沒有副作用。

**JWKS 檔弄丟了**：從 gateway 現行的 `jwt.jwks` 取回：`helm get values <gateway-release> -n monitoring`。

## 3. 緊急汰換（私鑰疑似外洩）

拿到私鑰的人可以偽造**任何**租戶的 token。撤銷清單一次只擋一個 token，擋不住無法列舉的偽造 token，唯一的處置是立刻換鑰，**不保留舊鑰**。

1. **產全新金鑰**（不要加 `--rotate`，JWKS 才會只含新鑰）：

   ```sh
   ( umask 077 && da-tools fed-key --namespace tenant-api > new-signing-key.secret.yaml )
   ```

2. **gateway 換成只有新鑰的 JWKS**，`helm upgrade` 後等它換完：

   ```sh
   kubectl rollout status deployment/federation-gateway -n monitoring
   ```

   舊 pod 全部消失後，舊鑰簽的 token（包含偽造的）才全部失效；回 0 時舊 pod 可能還在收尾，用 §2 第 3 步的 `kubectl get pod` 確認。沒等完就往下，重新簽發的 token 也可能打到舊 pod 被回 `401`。
3. **套用新私鑰，重啟 tenant-api，刪掉私鑰檔**（指令同 §2 第 4 步）。
4. **通知租戶重新取得 token**：合法的舊 token 也一起失效了，這是刻意的取捨。
5. **走事件流程**：[`secret-leak-remediation-sop.md`](secret-leak-remediation-sop.md)，並寫進 post-mortem。
