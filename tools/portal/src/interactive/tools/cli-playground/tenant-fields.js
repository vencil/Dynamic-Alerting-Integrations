---
title: "da-tools CLI Playground - tenant field check"
purpose: |
  tenantFieldError(name, value, several): null when the field's value is fine, else
  the tenant-id rule to show. Kept out of engine.js because
  check_cli_contract.py evaluates engine.js and commands.js on their own
  with node, outside the portal tree.
---

import { isValidTenantId, TENANT_ID_DESCRIPTION } from '../_common/validation/tenant-id.js';

// The fields that take tenant ids: the `tenant` / `tenant_id` positionals, `--tenant`, and
// `--tenants` (a comma-separated list, as `da-tools batch-diagnose` reads it).
const TENANT_FIELDS = new Set(['tenant', 'tenant_id', '--tenant']);
const TENANT_LIST_FIELDS = new Set(['--tenants']);

/* tenantFieldError - null when `value` is fine for the field `name`, else the
 * rule to show. An empty value is a field not filled in yet, not an error;
 * fields that do not take a tenant id are never checked. `several`: the field
 * takes several values, separated by spaces. */
function tenantFieldError(name, value, several = false) {
  if (!value) return null;
  let ids;
  if (TENANT_FIELDS.has(name)) ids = several ? value.trim().split(/\s+/) : [value];
  else if (TENANT_LIST_FIELDS.has(name)) ids = value.split(',');
  else return null;
  return ids.every(isValidTenantId) ? null : TENANT_ID_DESCRIPTION;
}

export { tenantFieldError };
