# mariadb-instance chart

本機示範用的 MariaDB，附 `mysqld-exporter`，讓平台有真的指標可以告警。**不要裝到正式環境**：只有一個 pod、沒有備份，內容是範例資料。

`scripts/setup.sh` 會用它建立 `db-a` 與 `db-b` 兩個實例，設定在 [`values-db-a.yaml`](../values-db-a.yaml) 與 [`values-db-b.yaml`](../values-db-b.yaml)。

自己裝一個：

```bash
helm install mariadb-db-a ./helm/mariadb-instance -n db-a --create-namespace \
  -f helm/values-db-a.yaml \
  --set mariadb.rootPassword="$(openssl rand -hex 16)" \
  --set mariadb.exporterPassword="$(openssl rand -hex 16)"
```

兩個密碼都要自己給：沒給時 chart 不會報錯，但資料庫起不來。全部參數見 [VALUES.md](VALUES.md)。
