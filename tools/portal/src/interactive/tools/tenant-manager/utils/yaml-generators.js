---
title: "Tenant Manager — YAML Generators"
purpose: |
  Pure functions that emit copy-pasteable YAML for tenant operational-mode
  toggles: per-tenant `_state_maintenance` / `_silent_mode` blocks, to turn
  a mode on (with an expiry) or off early. Used by the bulk-action modal
  (OperationalModeModal): the user selects N tenants, picks maintenance or
  silent mode, start or end, and pastes each fragment under tenants.<id>:
  in that tenant's existing file.

  No React, no side effects — pure string assembly.
---

// Both operational modes are tenant-config keys, not ConfigMap entries
// (#1988 silent, #2033 maintenance: the former `tenant-operational-modes`
// ConfigMap was read by nothing, and a file of that shape parses to zero
// tenants without an error). Each block is headed by a `# <id>` comment and
// is pasted under tenants.<id>: in that tenant's existing file. The blocks
// are fragments, not a file, so the modal offers copy only. Shapes follow
// docs/schemas/tenant-config.schema.json#/definitions/{maintenanceMode,
// silentMode}. `now` is injectable so expires is testable.
const OPERATIONAL_MODE_TTL_MS = 24 * 60 * 60 * 1000;

// RFC3339 (no milliseconds) timestamp OPERATIONAL_MODE_TTL_MS after `now`.
// Shared with the playground templates so no example expires at a fixed date.
function silentModeExpires(now = new Date()) {
  return rfc3339After(now, OPERATIONAL_MODE_TTL_MS);
}

// RFC3339 UTC (no milliseconds) timestamp `ms` after `now`. Also used by the
// Config Template Gallery's `{{expires:+N<h|d>}}` placeholders (#2033).
function rfc3339After(now, ms) {
  return new Date(now.getTime() + ms).toISOString().replace(/\.\d{3}Z$/, 'Z');
}

function perTenantBlocks(tenants, body) {
  const lines = [];
  tenants.forEach(name => {
    if (lines.length) lines.push('');
    lines.push(`# ${name}`);
    lines.push(...body);
  });
  return lines.join('\n');
}

function generateMaintenanceYaml(tenants, now = new Date()) {
  return perTenantBlocks(tenants, [
    '    _state_maintenance:',
    `      expires: "${silentModeExpires(now)}"`,
    '      reason: "Scheduled maintenance"',
  ]);
}

// Ending a mode early: the scalar 'disable', which the exporter reads as off
// for both keys (schema: stateFilterScalar / silentMode's scalar branch).
// Quoted so no YAML loader reads it as anything but the string.
function generateMaintenanceOffYaml(tenants) {
  return perTenantBlocks(tenants, ['    _state_maintenance: "disable"']);
}

function generateSilentModeOffYaml(tenants) {
  return perTenantBlocks(tenants, ['    _silent_mode: "disable"']);
}

function generateSilentModeYaml(tenants, now = new Date()) {
  return perTenantBlocks(tenants, [
    '    _silent_mode:',
    '      target: "all"',
    `      expires: "${silentModeExpires(now)}"`,
    '      reason: "Under investigation"',
  ]);
}

export {
  generateMaintenanceYaml, generateSilentModeYaml,
  generateMaintenanceOffYaml, generateSilentModeOffYaml,
  silentModeExpires, rfc3339After,
};
