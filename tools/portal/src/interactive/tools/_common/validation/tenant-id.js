---
title: "_common — tenant-id rule"
purpose: |
  The portal's one reader of the tenant-id rule (ADR-035). The rule is
  written once, as definitions.tenantId in docs/schemas/tenant-config.schema.json;
  ../data/tenant-id.json is the copy gen_tenant_id_json.py generates from it
  (`make tenant-id-json`; the tenant-id-json-check hook refuses a stale copy).

  Public API:
    isValidTenantId(id)     true when `id` is a string the rule admits
    TENANT_ID_DESCRIPTION   the rule in one sentence (the schema's description)

  Consumers: config-lint (each top-level tenant key), alert-builder and
  routing-trace (the `tenant` label value).
---

import TENANT_ID_RULE from '../data/tenant-id.json';

// The pattern is anchored with ^…$; ECMAScript's `$` does not match before a
// trailing newline, so `test` is a full match here.
const TENANT_ID_RE = new RegExp(TENANT_ID_RULE.pattern);

const TENANT_ID_DESCRIPTION = TENANT_ID_RULE.description;

function isValidTenantId(id) {
  return typeof id === 'string' && TENANT_ID_RE.test(id);
}

// A `tenant` label names a tenant (ADR-035): if set, its value must be a
// tenant id. An empty value is a row still being typed, not an error.
function isValidTenantLabel(labels) {
  const v = (labels || {}).tenant;
  return v === undefined || v === '' || isValidTenantId(v);
}

export { isValidTenantId, isValidTenantLabel, TENANT_ID_DESCRIPTION };
