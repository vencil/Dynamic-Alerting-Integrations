# tenant-api 快速試用

> 用 `curl` 讀寫租戶的告警設定，每次寫入都變成一個 Git commit。需要 Docker、`curl`、`jq`。

想在畫面上改告警，不需要這個 API，見[租戶指南](../../docs/getting-started/for-tenants.md)。

在 repo 根目錄執行，會啟動 tenant-api 與它需要的服務（第一次會先 build）：

```sh
docker compose -f try-local/docker-compose.yaml up -d oauth2-proxy
```

## 讀

```sh
API=http://localhost:8080/api/v1
curl -s $API/me | jq                            # 我是誰、能做什麼
curl -s $API/tenants | jq                       # 看得到的租戶
curl -s $API/tenants/db-demo/effective | jq     # 一個租戶合併後的設定
```

## 寫

寫入是整檔取代。先取回目前的內容與雜湊，寫入時帶上雜湊；這之間有人改過就會回 409，不會蓋掉對方的修改。

```sh
curl -s $API/tenants/db-demo > current.json
HASH=$(jq -r .source_hash current.json)
jq -r .raw_yaml current.json | sed 's/usage_percent: "50"/usage_percent: "60"/' > new.yaml

# 先檢查，不寫入
curl -s -X POST $API/tenants/db-demo/validate -H "X-DA-Base-Hash: $HASH" --data-binary @new.yaml | jq

# 寫入
curl -s -X PUT $API/tenants/db-demo -H "X-DA-Base-Hash: $HASH" --data-binary @new.yaml | jq
```

看產生的 commit：

```sh
git -C try-local/seed/conf.d log --oneline
```

## 還原與停止

```sh
make clean-local && git checkout try-local/seed/conf.d
rm -f current.json new.yaml
```

⚠️ 這個環境不用登入，每個人都是管理員，只能在本機用。正式環境由 oauth2-proxy 登入，見 [ADR-303](../../docs/adr/303-dev-auth-bypass.md)。

## 接下來

- 權限、寫入方式與端點：[tenant-api README](README.md)、[REFERENCE](REFERENCE.md#http-端點)
- 正式環境：[部署 tenant-api](../../docs/getting-started/for-platform-engineers.md#部署-tenant-api--da-portaltenant-manager)、[`tenant-api` chart](../../helm/tenant-api/README.md)
- 連同告警一起看：[try-local](../../try-local/README.md)
