# shellcheck shell=bash
# Driver of scripts/ops/exporter_capture_runtime.sh for the mariadb pack (the
# contract is in that script's header): a primary and a semi-synchronous
# replica, mysqld_exporter pointed at one node. The registry names two servers,
# the official `mariadb` image and Percona Server for MySQL 8.4, whose SQL for
# replication differs and which serves the renamed series; capture_server_up
# picks the set-up by the image.
#
# States:
#   primary   the exporter on the primary, with the replica attached as a
#             semi-sync client (the semi-sync rules read the primary)
#   replica   the exporter on the replica, which has replayed a transaction
#   galera    the exporter on a one-node Galera cluster (MariaDB only):
#             mysql_galera_status_info exists only on a cluster member
#
# The exporter connects as `exporter`, holding what mysqld_exporter's README
# asks for (PROCESS, REPLICATION CLIENT, SELECT), on MariaDB plus SLAVE MONITOR,
# which MariaDB ≥10.5 needs for SHOW SLAVE STATUS — nothing more, as at a
# tenant's.

MY_ROOT_PW=Ci_only_pw1
MY_MONITOR_PW=Ci_monitor_pw1
MY_REPL_PW=Ci_repl_pw1

capture_states() {
  printf '%s\n' primary replica galera
}

capture_exporter_port() {
  echo 9104
}

# _sql <container> <statements>: as root over TCP (the image's first-run setup
# server skips networking, so a TCP answer is the real server's).
_sql() {
  docker exec "$1" mariadb -h 127.0.0.1 -uroot -p"$MY_ROOT_PW" -N -e "$2"
}

capture_server_up() {
  case "$1" in
    */percona-server:*) _mysql_up "$1" ;;
    mariadb:*|*/mariadb:*) _mariadb_up "$1" ;;
    *) cannot_run "no set-up for the server image $1" ;;
  esac
}

# _mysql <container> <statements>: _sql for the mysql client.
_mysql() {
  docker exec "$1" mysql -h 127.0.0.1 -uroot -p"$MY_ROOT_PW" -N -e "$2"
}

_mysql_up() {
  local image=$1 primary="$CAP-srv-primary" replica="$CAP-srv-replica"
  local gtid=(--gtid-mode=ON --enforce-gtid-consistency=ON)
  run_container "$primary" -e MYSQL_ROOT_PASSWORD="$MY_ROOT_PW" "$image" --server-id=1 "${gtid[@]}"
  run_container "$replica" -e MYSQL_ROOT_PASSWORD="$MY_ROOT_PW" "$image" --server-id=2 "${gtid[@]}"
  wait_until 90 "the mysql primary" _mysql "$primary" "SELECT 1"
  wait_until 90 "the mysql replica" _mysql "$replica" "SELECT 1"
  # Outside the binlog on each node, as on MariaDB: the replica would replay
  # the primary's CREATE USER on top of its own.
  local monitor="CREATE USER 'exporter'@'%' IDENTIFIED BY '$MY_MONITOR_PW' WITH MAX_USER_CONNECTIONS 3;
    GRANT PROCESS, REPLICATION CLIENT, SELECT ON *.* TO 'exporter'@'%'"
  _mysql "$primary" "SET sql_log_bin=0; $monitor; CREATE USER 'repl'@'%' IDENTIFIED BY '$MY_REPL_PW';
    GRANT REPLICATION SLAVE ON *.* TO 'repl'@'%';
    INSTALL PLUGIN rpl_semi_sync_source SONAME 'semisync_source.so';
    SET GLOBAL rpl_semi_sync_source_enabled=ON" >/dev/null || cannot_run "could not set up the mysql primary"
  _mysql "$replica" "SET sql_log_bin=0; $monitor;
    INSTALL PLUGIN rpl_semi_sync_replica SONAME 'semisync_replica.so';
    SET GLOBAL rpl_semi_sync_replica_enabled=ON, GLOBAL super_read_only=ON" >/dev/null \
    || cannot_run "could not set up the mysql replica"
  _mysql "$replica" "CHANGE REPLICATION SOURCE TO SOURCE_HOST='$primary', SOURCE_USER='repl',
    SOURCE_PASSWORD='$MY_REPL_PW', SOURCE_AUTO_POSITION=1, GET_SOURCE_PUBLIC_KEY=1; START REPLICA" >/dev/null \
    || cannot_run "could not start the mysql replica"
  _mysql "$primary" "CREATE DATABASE capture_probe; CREATE TABLE capture_probe.t (i INT PRIMARY KEY);
    INSERT INTO capture_probe.t VALUES (1)" >/dev/null || cannot_run "could not write to the mysql primary"
  wait_until 30 "replay on the mysql replica" docker exec "$replica" sh -c \
    "mysql -h 127.0.0.1 -uroot -p\"\$MYSQL_ROOT_PASSWORD\" -N -e 'SELECT COUNT(*) FROM capture_probe.t' | grep -qx 1"
  wait_until 30 "the replica as a semi-sync client" docker exec "$primary" sh -c \
    "mysql -h 127.0.0.1 -uroot -p\"\$MYSQL_ROOT_PASSWORD\" -N -e \"SHOW STATUS LIKE 'Rpl_semi_sync_source_clients'\" | grep -q '[[:space:]]1\$'"
}

_mariadb_up() {
  local image=$1 primary="$CAP-srv-primary" replica="$CAP-srv-replica" galera="$CAP-srv-galera" pos
  # A cluster of one: --wsrep-new-cluster bootstraps it, no peer needed.
  run_container "$galera" -e MARIADB_ROOT_PASSWORD="$MY_ROOT_PW" "$image" \
    --wsrep-on=ON --wsrep-provider=/usr/lib/galera/libgalera_smm.so --wsrep-new-cluster \
    --wsrep-cluster-address=gcomm:// --binlog-format=ROW --innodb-autoinc-lock-mode=2
  run_container "$primary" -e MARIADB_ROOT_PASSWORD="$MY_ROOT_PW" "$image" \
    --server-id=1 --log-bin --rpl-semi-sync-master-enabled=ON
  run_container "$replica" -e MARIADB_ROOT_PASSWORD="$MY_ROOT_PW" "$image" \
    --server-id=2 --rpl-semi-sync-slave-enabled=ON --read-only=ON
  wait_until 90 "the mariadb primary" _sql "$primary" "SELECT 1"
  wait_until 90 "the mariadb replica" _sql "$replica" "SELECT 1"
  wait_until 90 "the mariadb galera node" _sql "$galera" "SELECT 1"
  # MAX_USER_CONNECTIONS 3 is the README's: one scrape opens up to two, and the
  # runtime script scrapes one at a time.
  local monitor="CREATE USER 'exporter'@'%' IDENTIFIED BY '$MY_MONITOR_PW' WITH MAX_USER_CONNECTIONS 3;
    GRANT PROCESS, REPLICATION CLIENT, SLAVE MONITOR, SELECT ON *.* TO 'exporter'@'%'"
  # Users made outside the binlog on each node, then replication from the
  # primary's position now: nothing the replica would replay a second time.
  _sql "$primary" "SET sql_log_bin=0; $monitor; CREATE USER 'repl'@'%' IDENTIFIED BY '$MY_REPL_PW';
    GRANT REPLICATION SLAVE ON *.* TO 'repl'@'%'" >/dev/null \
    || cannot_run "could not create the mariadb users on the primary"
  _sql "$replica" "$monitor" >/dev/null || cannot_run "could not create the mariadb user on the replica"
  _sql "$galera" "$monitor" >/dev/null || cannot_run "could not create the mariadb user on the galera node"
  pos=$(_sql "$primary" "SELECT @@gtid_binlog_pos") || cannot_run "could not read the primary's gtid position"
  _sql "$replica" "SET GLOBAL gtid_slave_pos='$pos';
    CHANGE MASTER TO MASTER_HOST='$primary', MASTER_USER='repl', MASTER_PASSWORD='$MY_REPL_PW',
    MASTER_USE_GTID=slave_pos; START SLAVE" >/dev/null || cannot_run "could not start the mariadb replica"
  # A transaction for the replica to replay, and the primary counting it as a
  # semi-sync client — the two things the states' identities assert.
  _sql "$primary" "CREATE DATABASE capture_probe; CREATE TABLE capture_probe.t (i INT);
    INSERT INTO capture_probe.t VALUES (1)" >/dev/null || cannot_run "could not write to the mariadb primary"
  # The row, not the table: SELECT on an empty table succeeds as well.
  wait_until 30 "replay on the mariadb replica" docker exec "$replica" sh -c \
    "mariadb -h 127.0.0.1 -uroot -p\"\$MARIADB_ROOT_PASSWORD\" -N -e 'SELECT COUNT(*) FROM capture_probe.t' | grep -qx 1"
  wait_until 30 "the replica as a semi-sync client" docker exec "$primary" sh -c \
    "mariadb -h 127.0.0.1 -uroot -p\"\$MARIADB_ROOT_PASSWORD\" -N -e \"SHOW STATUS LIKE 'Rpl_semi_sync_master_clients'\" | grep -q '[[:space:]]1\$'"
}

# mysqld_exporter v0.21.0 reads the server's address and user from flags or a
# my.cnf, and only the password from the environment. A my.cnf is the
# connection, like the other drivers' environment variables: written per state,
# mounted where the exporter looks by default (.my.cnf in its working directory,
# set here rather than left to the image).
capture_exporter_args() {
  local cnf="$WORK/my.$1.cnf"
  printf '[client]\nhost=%s\nport=3306\nuser=exporter\npassword=%s\n' "$CAP-srv-$1" "$MY_MONITOR_PW" > "$cnf" \
    || cannot_run "could not write $cnf"
  chmod 644 "$cnf" || cannot_run "could not make $cnf readable"
  printf '%s\n' -w / -v "$cnf:/.my.cnf:ro"
}

capture_scrape_ready() {
  grep -q '^mysql_up 1$' "$1"
}
