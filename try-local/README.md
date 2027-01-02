# 在本機試用整套平台

> 在自己的電腦上跑起整套平台，看到一個告警真的觸發。只需要 Docker。

```bash
cd try-local
cp .env.example .env
docker compose up -d
```

平台元件從這份原始碼 build，第一次會比較久。build 完約 1 分鐘後可以打開下面的頁面，告警約 3 分鐘後觸發：

| 開這個 | 你會看到 |
|---|---|
| <http://localhost:9090/alerts>（Prometheus） | `MariaDBHighConnectionsCritical` 正在觸發 |
| [Tenant Manager](http://localhost:8080/assets/jsx-loader.html?component=tenant-manager&lang=zh) | 兩個示範租戶。按「閾值」改值並儲存，會產生一個真實的 Git commit |
| <http://localhost:9093>（Alertmanager） | 同一個告警，以及被它壓下的 warning |
| <http://localhost:3000>（Grafana） | 聯邦撤銷的安全儀表板，見[第二幕](#第二幕看偵測抓到竄改) |

確認整條鏈正常：`make smoke-local`（需要 `curl` 與 `jq`）。清乾淨：`make clean-local`。`make` 與以下含 `try-local/` 路徑的指令，都在 repo 根目錄執行。

Windows 請用 WSL2，並把 repo clone 到 WSL2 的檔案系統內，不要從 `C:\` 執行。Docker 若是直接裝在 WSL2 裡（不是 Docker Desktop），試用期間請開著 WSL2 的終端機：全部關掉後 WSL2 會自動停止，網頁就連不上。

## 試試看

1. **看告警為什麼觸發**：`db-demo` 的連線使用率是 95%，超過它設定的 critical 閾值 90%。warning 閾值 50% 也超過了，所以在 Alertmanager 會看到 warning 被 critical 壓下。
2. **改閾值**：在 Tenant Manager 改 `db-demo` 的值並儲存，再看產生的 commit：

   ```bash
   git -C try-local/seed/conf.d log --oneline
   ```

3. **開維護模式**：勾選 `db-demo`，按「維護模式」。約 30 秒後告警消失，結束後重新計時再觸發。
4. **看靜默**：`cache-demo` 開了靜默，它的告警留在 Prometheus，但不通知任何人。

Tenant Manager 只管設定，不顯示觸發中的告警；告警狀態看 Prometheus 與 Alertmanager。

只想看 Tenant Manager、不要監控，改跑 `docker compose up oauth2-proxy`。

## 第二幕：看偵測抓到竄改

租戶拿 token 拉回自己的指標；token 撤銷後，若有人偷偷把撤銷紀錄刪掉，它就會復活。這個儀表板顯示平台怎麼抓到這件事（[設計](../docs/adr/406-detecting-a-silently-undone-federation-token-revocation.md)）。

```bash
make chaos-tamper     # 模擬撤銷紀錄被刪；約 1 分鐘內 Tamper status 變紅，不用重新整理
make chaos-heal       # 復原
```

其他情境用 `bash try-local/chaos.sh <情境>`：

| 情境 | 模擬什麼 | 哪一格會變 |
|---|---|---|
| `tamper` | 已撤銷的 token 被復活 | Tamper status |
| `stale` | 偵測程式停擺 | Reconciler freshness |
| `drift` | 撤銷日誌格式變了，有些讀不懂 | Coverage integrity |
| `failopen` | gateway 讀不到撤銷清單 | Gateway fail-open |
| `heal` | 恢復正常 | 全部 |

資料是合成的；儀表板與門檻和正式環境用同一份檔案。

## 這裡和正式環境的差別

- **不用登入**，每個人都是管理員。所以所有 port 只開在 `127.0.0.1`，不要改成對外開放。這個模式在 Kubernetes 裡會拒絕啟動（[說明](../docs/adr/303-dev-auth-bypass.md)）。
- **租戶資料**來自 `seed/conf.d`，沒有真的資料庫，指標是預先塞進去的。
- **Saved View 與群組**存在 Docker volume `tenant-api-state`，`make clean-local` 會一起清掉。tenant-api 執行時不要直接改裡面的檔案，會被它覆蓋。

## 排錯

| 症狀 | 處理 |
|---|---|
| port 被占用 | 改 `.env` 裡的 `EXPOSE_*_PORT`，再 `make clean-local && docker compose -f try-local/docker-compose.yaml up -d` |
| 更新原始碼後畫面沒變，或告警不觸發 | `docker compose up -d --build` |
| 等了 3 分鐘仍沒有告警 | `docker compose logs seed-metrics prometheus` |
| 告警觸發後又消失 | pushgateway 重啟過，資料沒了。`docker compose up -d seed-metrics` 重新塞入 |
| Windows 上網頁突然連不上 | WSL2 停了。重新打開 WSL2 終端機，服務會自己恢復；告警要再跑一次 `docker compose up -d seed-metrics` |
| `:8080` 回 502 | portal 或 tenant-api 還在啟動，用 `docker compose ps` 確認 |
| build 失敗 | 需要連得到 Docker Hub、quay.io，以及 npm、Go、PyPI、Alpine 的套件來源 |
| build 失敗，訊息有 `failed to parse platform` | Docker 少了 buildx，用 Homebrew 裝的 Docker 不含它。執行 `brew install docker-buildx`，再照 `brew info docker-buildx` 的說明修改 `~/.docker/config.json`，Docker 才找得到它 |
| 想把示範設定還原 | `make clean-local && git checkout try-local/seed/conf.d` |

沒有 `make` 時：`bash try-local/smoke.sh`；清除用 `docker compose down -v --remove-orphans`。

## 下一步

- **部署到 Kubernetes**：[平台工程師指南](../docs/getting-started/for-platform-engineers.md)，chart 在 [`helm/`](../helm/README.md)
- **接上既有的 Prometheus**：[整合指南](../docs/integration/byo-prometheus-integration.md)
- **管理自己的告警**：[租戶指南](../docs/getting-started/for-tenants.md)
- **寫規則包**：[領域專家指南](../docs/getting-started/for-domain-experts.md)
- **動手跑命令列工具**：[da-tools QUICKSTART](../components/da-tools/app/QUICKSTART.md)、[實作課](../docs/getting-started/hands-on-lab.md)
