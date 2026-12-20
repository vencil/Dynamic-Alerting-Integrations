"""Domain constants for Dynamic Alerting platform.

Split from the former shared-lib facade in v2.3.0 for reduced coupling;
import from this module directly (the facade was retired in #5021).
"""
from __future__ import annotations

import re
from typing import Any, Final

# ============================================================
# Duration patterns (regex + multipliers)
# ============================================================
_DURATION_RE: Final[re.Pattern[str]] = re.compile(r"^(\d+\.?\d*)([smhd])$")
_DURATION_MULTIPLIERS: Final[dict[str, int]] = {"s": 1, "m": 60, "h": 3600, "d": 86400}

# ============================================================
# Three-state helpers
# ============================================================
_DISABLED_VALUES: Final[frozenset[str]] = frozenset(("disable", "disabled", "off", "false"))

# ============================================================
# HTTP helpers (shared across ops tools that query Prometheus / Alertmanager)
# ============================================================
_ALLOWED_SCHEMES: Final[frozenset[str]] = frozenset(("http", "https"))

# ============================================================
# Published documentation (#1447)
# ============================================================
# ⛔ Anything these tools PRINT for a human to act on has to name something
# that human can open.  The audience is routinely a customer whose repository
# holds `conf.d/` and whatever `da-tools init` wrote — a `docs/...` or
# `scripts/...` path is a dead reference over there, and the tool shipped as
# a container image so there is no repo checkout to fall back on.
#
# `mkdocs.yml` builds every page under `docs/` (only `exclude_docs` holds any
# back) and leaves `use_directory_urls` at its default, so a repo-relative
# `docs/a/b.md` is served at `<base>a/b/`.
DOCS_SITE_BASE: Final[str] = (
    "https://vencil.github.io/Dynamic-Alerting-Integrations/"
)
# How to obtain `da-tools` itself. Printed by tools whose output tells the
# reader to run another `da-tools` subcommand.
DOCS_INSTALL_URL: Final[str] = (
    DOCS_SITE_BASE + "migration-toolkit-installation/"
)

# ============================================================
# Operator-mode Alertmanager routing (#3572)
# ============================================================
# ⛔ One text, printed by every operator-path tool that used to emit
# AlertmanagerConfig CRDs (operator-generate, migrate-to-operator) when it is
# asked for routing. The route generator is the one Alertmanager route
# renderer: the Prometheus Operator puts AlertmanagerConfig routes first with
# `continue: true` and a namespace matcher, so the platform routes could never
# come first. Callers print it through `i18n_text(ZH, EN)`.

#: The one command that creates or updates the Alertmanager's configSecret
#: from a rendered alertmanager.yaml (#3900: server-side, so a large config
#: meets no last-applied annotation limit; --force-conflicts keeps the
#: overwrite the client-side apply it replaces always did, also of a Secret
#: first made by `kubectl create`). Every remedy and checklist that
#: teaches it reads it from here.
OPERATOR_CONFIG_APPLY_COMMAND: Final[str] = (
    "kubectl create secret generic <secret> -n <namespace> --from-file=alertmanager.yaml "
    "--dry-run=client -o yaml | kubectl apply --server-side --force-conflicts -f -")

OPERATOR_ROUTING_REMEDY_EN: Final[str] = (
    "Alertmanager routing is no longer generated as AlertmanagerConfig CRDs (#3572): "
    "the Prometheus Operator puts their routes first with continue: true and a "
    "namespace matcher, so the platform routes (Watchdog, custom isolation, synthetic "
    "probe, sentinel) could not come first. Render alertmanager.yaml with the route "
    "generator and give it to the Alertmanager as its configSecret:\n"
    "  da-tools generate-routes --config-dir conf.d --output-alertmanager "
    "--base-config <your alertmanager.yaml> -o alertmanager.yaml\n"
    "  " + OPERATOR_CONFIG_APPLY_COMMAND + "\n"
    "  then set the Alertmanager's configSecret to <secret> "
    "(kube-prometheus-stack: alertmanager.alertmanagerSpec.configSecret)."
)
OPERATOR_ROUTING_REMEDY_ZH: Final[str] = (
    "Alertmanager 路由不再以 AlertmanagerConfig CRD 產生（#3572）：Prometheus Operator "
    "會把它們的路由排在最前面、強制 continue: true 並加上 namespace matcher，平台路由"
    "（Watchdog、custom 隔離、synthetic probe、sentinel）因此無法排在第一。請用路由產生器"
    "產出 alertmanager.yaml，交給 Alertmanager 當作它的 configSecret：\n"
    "  da-tools generate-routes --config-dir conf.d --output-alertmanager "
    "--base-config <你的 alertmanager.yaml> -o alertmanager.yaml\n"
    "  " + OPERATOR_CONFIG_APPLY_COMMAND + "\n"
    "  再把 Alertmanager 的 configSecret 設為 <secret>"
    "（kube-prometheus-stack：alertmanager.alertmanagerSpec.configSecret）。"
)

# ============================================================
# Reserved Tenant Config Keys
# ============================================================
# The top-level `_` keys are listed once, in
# components/threshold-exporter/app/pkg/config/reserved_keys.json (ADR-038);
# the block below is generated from it, as are Go's copies
# (pkg/config/reserved_keys_gen.go) and the two schemas' `_` keys.
#
# VALID_RESERVED_KEYS / VALID_RESERVED_PREFIXES: the reserved tenant keys
# (read in a tenant's own config) and the prefixes that reserve every key
# under them. TENANT_ROUTING_KEYS / PLATFORM_ROUTING_KEYS: the `_routing`
# keys the route generator reads in a tenant's config / at the top level of
# a root conf.d `_` file (#2983). TOP_LEVEL_READ_ELSEWHERE: the `_` keys
# another reader takes from the top level of a root `_` file, so
# validate_config never reports them (#2386; pinned beside da-guard's by
# tests/shared/defaults_wrapper_matrix.json). The policy readers use it too,
# to keep platform-level keys out of a tenant's reserved keys.
# RETIRED_RESERVED_KEYS: keys nothing reads any more, with the hint printed.
# BEGIN GENERATED reserved keys — scripts/tools/dx/sync_schema.py --update writes this
# block from components/threshold-exporter/app/pkg/config/reserved_keys.json. DO NOT EDIT.
VALID_RESERVED_KEYS: Final[set[str]] = {
    "_custom_alerts",
    "_expected_exporters",
    "_log_projection",
    "_metadata",
    "_partition_owners",
    "_profile",
    "_routing",
    "_routing_migrated",
    "_routing_profile",
    "_severity_dedup",
    "_silent_mode",
}
VALID_RESERVED_PREFIXES: Final[tuple[str, ...]] = ("_state_", "_routing")
TENANT_ROUTING_KEYS: Final[frozenset[str]] = frozenset({
    "_routing",
    "_routing_migrated",
    "_routing_profile",
})
PLATFORM_ROUTING_KEYS: Final[frozenset[str]] = frozenset({
    "_routing_defaults",
    "_routing_enforced",
})
TOP_LEVEL_READ_ELSEWHERE: Final[frozenset[str]] = frozenset({
    "_policies",
    "_routing_defaults",
    "_routing_enforced",
})
RETIRED_RESERVED_KEYS: Final[dict[str, str]] = {
    "_namespaces":
        "removed: nothing read it; diagnose takes a tenant's namespaces from the exporter series' `namespace` label. Delete the key",
    "_routing_receiver_type":
        "no longer read: set the receiver type as `_routing.receiver.type`",
}
# Each key's and prefix's readers, reader -> the layers it reads it in.
RESERVED_KEY_READERS: Final[dict[str, dict[str, tuple[str, ...]]]] = {
    "_custom_alerts": {
        "exporter": ("tenant", "platform_tenants", "profile"),
        "custom_alert_compiler": ("tenant", "platform_tenants", "profile"),
    },
    "_expected_exporters": {
        "exporter": ("tenant", "platform_tenants", "profile"),
    },
    "_log_projection": {
        "log_projection": ("tenant", "platform_tenants", "profile"),
    },
    "_metadata": {
        "exporter": ("tenant", "platform_tenants", "profile"),
    },
    "_partition_owners": {
        "exporter": ("tenant", "platform_tenants"),
    },
    "_policies": {
        "policy_engine": ("platform_top",),
    },
    "_profile": {
        "exporter": ("tenant", "platform_tenants"),
    },
    "_routing": {
        "generator": ("tenant", "platform_tenants"),
    },
    "_routing_defaults": {
        "generator": ("platform_top",),
    },
    "_routing_enforced": {
        "generator": ("platform_top",),
    },
    "_routing_migrated": {
        "generator": ("tenant", "platform_tenants"),
    },
    "_routing_profile": {
        "generator": ("tenant", "platform_tenants"),
    },
    "_severity_dedup": {
        "exporter": ("tenant", "platform_tenants"),
        "generator": ("tenant", "platform_tenants"),
    },
    "_silent_mode": {
        "exporter": ("tenant", "platform_tenants", "profile"),
    },
}
RESERVED_PREFIX_READERS: Final[tuple[tuple[str, dict[str, tuple[str, ...]]], ...]] = (
    ("_state_", {
        "exporter": ("tenant", "platform_tenants", "profile"),
    }),
    ("_routing", {}),
)
# END GENERATED reserved keys

# ============================================================
# Recipe contract
# ============================================================
# (#3387: the per-tenant custom-alert cap is no longer copied here — da-guard's
# custom_alert_over_cap judges it. #4099: nor is the forecast's longest
# lookback — the one copy is the compiled-pack override in
# .github/custom-rule-policy.yaml.)
# BEGIN GENERATED recipe contract — scripts/tools/dx/gen_recipe_contract.py --update writes this
# block from components/threshold-exporter/app/pkg/config/recipe_contract.json. DO NOT EDIT.
THRESHOLD_NUMBER_PATTERN: Final[str] = "^(?:\\+|-)?(?:[0-9](?:[0-9](?:[0-9](?:[0-9](?:[0-9](?:[0-9](?:[0-9](?:[0-9](?:[0-9](?:[0-9](?:[0-9](?:[0-9](?:[0-9](?:[0-9](?:[0-9](?:[0-9](?:[0-9](?:[0-9](?:[0-9](?:[0-9](?:\\.)?|\\.[0-9]{0,1})?|\\.[0-9]{0,2})?|\\.[0-9]{0,3})?|\\.[0-9]{0,4})?|\\.[0-9]{0,5})?|\\.[0-9]{0,6})?|\\.[0-9]{0,7})?|\\.[0-9]{0,8})?|\\.[0-9]{0,9})?|\\.[0-9]{0,10})?|\\.[0-9]{0,11})?|\\.[0-9]{0,12})?|\\.[0-9]{0,13})?|\\.[0-9]{0,14})?|\\.[0-9]{0,15})?|\\.[0-9]{0,16})?|\\.[0-9]{0,17})?|\\.[0-9]{0,18})?|\\.[0-9]{0,19})?|\\.[0-9]{1,20})(?:[eE](?:\\+|-)?[0-9]+)?$"
THRESHOLD_TRIM_CODE_POINTS: Final[frozenset[int]] = frozenset((0x9, 0xA, 0xB, 0xC, 0xD, 0x20, 0x85, 0xA0, 0x1680, 0x2000, 0x2001, 0x2002, 0x2003, 0x2004, 0x2005, 0x2006, 0x2007, 0x2008, 0x2009, 0x200A, 0x2028, 0x2029, 0x202F, 0x205F, 0x3000))
EDIT_INT_PATTERN: Final[str] = "^(?:0|-?[1-9][0-9]*)$"
EDIT_FLOAT_PATTERN: Final[str] = "^-?(?:(?:0|[1-9][0-9]*)\\.[0-9]+|[1-9]\\.(?:0|[0-9]*[1-9])e(?:\\+0|[+-][1-9][0-9]*))$"
EDIT_INT_MAX_LENGTH: Final[int] = 18
# END GENERATED recipe contract

# ============================================================
# Timing Guardrails
# ============================================================
# Format: (min_seconds, max_seconds, description)
GUARDRAILS: Final[dict[str, tuple[int, int, str]]] = {
    "group_wait": (5, 300, "5s–5m"),
    "group_interval": (5, 300, "5s–5m"),
    "repeat_interval": (60, 259200, "1m–72h"),
}

# Platform defaults (used when tenant doesn't specify)
PLATFORM_DEFAULTS: Final[dict[str, Any]] = {
    "group_by": ["alertname", "tenant"],
    "group_wait": "30s",
    "group_interval": "5m",
    "repeat_interval": "4h",
}

# ============================================================
# Receiver Types
# ============================================================
# Each type maps to: am_key (Alertmanager config key), required (every field
# must be set), optional, and — where a type needs EXACTLY ONE of a field group —
# exactly_one_of (list of groups; both-set and none-set are errors). Fields in a
# group are also listed in `optional` so code that walks "every field this type
# accepts" (required + optional) still sees them.
#
# The presence contract (required + exactly_one_of) is shared with
# docs/schemas/tenant-config.schema.json, the hub:
# tests/shared/test_receiver_spec_parity.py pins this dict to it (including the
# accepted field set). No Go copy judges receivers (ADR-036 §9).
# Optional values (#2295) are read from the schema at run time
# (_lib_validation.receiver_optional_problem): a property referencing
# definitions.yamlBool takes a boolean or null (#2906: the schema's YAML 1.1
# boolean words are refused as strings — the generator judges by type), and
# http_config follows Alertmanager's rules (HTTP_CONFIG_AUTH_FIELDS below).
RECEIVER_TYPES: Final[dict[str, dict[str, Any]]] = {
    "webhook": {
        "am_key": "webhook_configs",
        "required": ["url"],
        "optional": ["send_resolved", "http_config"],
    },
    "email": {
        "am_key": "email_configs",
        # `from` is required per-receiver: the platform configures SMTP per
        # receiver (smarthost) with no global smtp_* block, and Alertmanager
        # rejects an email_config without `from` UNLESS a global smtp_from is set
        # ("no global SMTP from set" at config load). Same per-receiver SMTP
        # assumption that already makes `smarthost` required.
        "required": ["to", "smarthost", "from"],
        "optional": ["auth_username", "auth_password", "require_tls",
                      "html", "text", "headers", "send_resolved"],
    },
    "slack": {
        "am_key": "slack_configs",
        "required": ["api_url"],
        "optional": ["channel", "title", "text", "title_link", "icon_emoji",
                      "send_resolved"],
    },
    "teams": {
        "am_key": "msteams_configs",
        "required": ["webhook_url"],
        "optional": ["title", "text", "send_resolved"],
    },
    "rocketchat": {
        "am_key": "webhook_configs",
        "required": ["url"],
        "optional": ["send_resolved"],
        "metadata": ["channel", "username", "icon_url"],  # documented but not passed to AM
    },
    "pagerduty": {
        "am_key": "pagerduty_configs",
        "required": [],
        # Alertmanager needs one of the two, and given both it uses the Events
        # API v1 via service_key and silently ignores routing_key
        # (notify/pagerduty/pagerduty.go) — so both-set is rejected as well.
        "exactly_one_of": [["service_key", "routing_key"]],
        "optional": ["service_key", "routing_key", "severity", "description",
                      "client", "client_url", "send_resolved"],
    },
}

# http_config keys Alertmanager accepts at most ONE of (#2295):
# prometheus/common HTTPClientConfig.Validate refuses every pair, and the whole
# config then fails to reload. basic_auth / oauth2 / authorization are mappings
# (an empty mapping counts as set); bearer_token is a string ("" counts as
# unset). Rows of receiver_presence_cases.json pin it. Alertmanager's fifth,
# bearer_token_file, is not here: #3257 refuses every file-reference key of a
# conf.d receiver before this rule is read
# (_lib_validation.receiver_file_reference_problem).
HTTP_CONFIG_AUTH_FIELDS: Final[tuple[str, ...]] = (
    "basic_auth", "oauth2", "authorization", "bearer_token",
)
HTTP_CONFIG_AUTH_MAPPINGS: Final[frozenset[str]] = frozenset(
    {"basic_auth", "oauth2", "authorization"})

# ============================================================
# Webhook Domain Allowlist (SSRF prevention)
# ============================================================
# Maps receiver type → list of fields that contain URLs to validate
RECEIVER_URL_FIELDS: Final[dict[str, list[str]]] = {
    "webhook":    ["url"],
    "email":      ["smarthost"],      # host:port format
    "slack":      ["api_url"],
    "teams":      ["webhook_url"],
    "rocketchat": ["url"],
    "pagerduty":  [],                 # service_key / routing_key, no URL
}

# ============================================================
# Exporter-kind Inference Maps (Job name + Metric prefix → kind)
# ============================================================
# JOB_DB_MAP: Prometheus job name → exporter kind（完整比對 + 關鍵字比對）；
#   blind_spot_discovery 用它判 live target 是哪一種 exporter。值必須是租戶
#   `_expected_exporters` 能宣告的 kind（registry 帶 presence 的 pack，#4026、#4097）
#   的子集——只涵蓋資料庫類的 kind。⛔ 刻意不收 nginx、jvm：`nginx` 這個關鍵字會
#   命中平台的 ingress-nginx job，jvm 則從 job 名稱看不出來；所以 live 的 nginx／jvm
#   exporter 在 blind-spot 是 `unrecognized`、不會是 blind spot（宣告了仍算 covered）；
#   tests/rulepacks/test_exporter_presence.py 與 tests/ops/test_blind_spot_discovery.py 守著。
# 指標名稱前綴 → kind 不在這裡：由 threshold registry 的 metric_prefixes 決定
# （_registry_lib.pack_of_metric，#4270）。
JOB_DB_MAP: Final[dict[str, str]] = {
    # MariaDB / MySQL
    "mysql": "mariadb", "mariadb": "mariadb", "mysqld": "mariadb",
    "mysqld_exporter": "mariadb", "mysql_exporter": "mariadb",
    # PostgreSQL
    "postgres": "postgresql", "postgresql": "postgresql", "pg": "postgresql",
    "postgres_exporter": "postgresql",
    # Redis
    "redis": "redis", "redis_exporter": "redis",
    # MongoDB
    "mongo": "mongodb", "mongodb": "mongodb", "mongodb_exporter": "mongodb",
    # Kafka
    "kafka": "kafka", "kafka_exporter": "kafka",
    # RabbitMQ
    "rabbitmq": "rabbitmq", "rabbit": "rabbitmq",
    # Elasticsearch
    "elasticsearch": "elasticsearch", "elastic": "elasticsearch",
    "es": "elasticsearch",
    # Oracle
    "oracle": "oracle", "oracledb": "oracle", "oracledb_exporter": "oracle",
    # ClickHouse
    "clickhouse": "clickhouse",
    # DB2
    "db2": "db2",
}

# ============================================================
# Onboard Hints (pipeline state between onboard → scaffold)
# ============================================================
ONBOARD_HINTS_FILENAME: Final[str] = "onboard-hints.json"
