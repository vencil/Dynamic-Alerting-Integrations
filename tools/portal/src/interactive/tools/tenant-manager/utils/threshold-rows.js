---
title: "Tenant Manager — a tenant's thresholds as rows"
purpose: |
  Turns tenant-api's answers for one tenant into the rows ThresholdsModal
  shows. The keys, their packs and their platform values come from the
  generated rule-pack data (threshold registry); nothing is listed here.

  thresholdSections({ effective, ownKeys, notServed }) returns one section
  per pack, in pack order: { pack, label, shown, rows }. `shown` says the
  pack applies to the tenant: it declares that exporter
  (`_expected_exporters`), or it writes one of the pack's keys itself, or
  the platform gives every key of the pack a value (the Kubernetes pack),
  so there is nothing to switch on. A tenant that declares no exporter gets
  every pack. Keys no pack knows come last, in a section with pack ''.

  A row's `state`:
    on         a threshold is served
    unset      no value anywhere: the alert never fires
    covered    no value of its own, but its `_critical` or `{label="…"}`
               key has one
    off        switched off with a disable word
    scheduled  a value per time window; with a `reason`, part of it is
               not used
    ignored    written, but threshold-exporter does not use what is
               written; `reason` is its own reason code

  `structured`: the value is not one number, so it cannot be typed here.
  `inherited`: the value shown is the one in effect without the tenant.

  unprotectedRows(sections) are the shown registry keys with nothing served,
  as the `unset_thresholds` notice counts them
  (pkg/config/unset_thresholds.go): a key switched off is the tenant's
  decision, a served `_critical` or `{label="…"}` key covers its base, and
  such a key is never counted itself.

  Pure functions, no React.
---

import { PACK_ORDER, RULE_PACK_DATA, getPackThresholds } from '../../_common/data/rule-packs.js';
import { isCriticalKey, readThresholdRow, thresholdScalarText } from '../../_common/validation/threshold-value.js';
import { expectedExporterKindsOf } from './expected-exporters.js';

const CRITICAL = '_critical';

/** The registry key a tenant key belongs to: `k_critical` and `k{…}` are k's. */
function baseKeyOf(key) {
  const brace = key.indexOf('{');
  const name = brace < 0 ? key : key.slice(0, brace);
  return isCriticalKey(name) ? name.slice(0, -CRITICAL.length) : name;
}

function tierOf(key) {
  return isCriticalKey(key) ? 'critical' : 'base';
}

/** Whether text can be sent as the value of *key*: a number or a disable word. */
function isWritableThreshold(key, text) {
  const { kind } = readThresholdRow(text, tierOf(key));
  return kind === 'number' || kind === 'disabled';
}

// The exporter's reasons that name part of a schedule, the rest of which it
// serves (pkg/config/not_served.go, notServedReasonTable).
const PART_OF_SCHEDULE = ['window_invalid', 'value_unparsed', 'value_unparsed_dropped'];

function stateOf(kind, reason) {
  if (kind === 'absent') return 'unset';
  if (kind === 'disabled') return 'off';
  if (kind === 'structured' && (!reason || PART_OF_SCHEDULE.includes(reason))) return 'scheduled';
  return reason || kind !== 'number' ? 'ignored' : 'on';
}

function rowOf(key, meta, { effective, ownKeys, notServed }) {
  const value = effective[key];
  const reason = notServed[key] ? notServed[key].reason : '';
  const state = stateOf(readThresholdRow(value, tierOf(key)).kind, reason);
  return {
    key,
    registered: Boolean(meta),
    unit: (meta && meta.unit) || '',
    // The value the product ships, or the registry's reference number when
    // it ships none (`declared`). A deployment may set its own default: only
    // an inherited row shows that one, as its value.
    builtInValue: meta && !meta.declared ? meta.value : null,
    reference: meta && meta.declared ? meta.value : null,
    text: thresholdScalarText(value) || '',
    own: ownKeys.has(key),
    inherited: state === 'on' && !ownKeys.has(key),
    structured: typeof value === 'object' && value !== null,
    state,
    reason,
  };
}

function thresholdSections({ effective, ownKeys, notServed = {} }) {
  const ctx = { effective, ownKeys, notServed };
  const kinds = expectedExporterKindsOf(effective._expected_exporters);
  // Every other threshold key in effect, by the registry key it belongs to.
  const extras = new Map();
  const known = new Set(PACK_ORDER.flatMap((pack) => Object.keys(getPackThresholds(pack))));
  for (const key of Object.keys(effective).sort()) {
    if (key.startsWith('_') || known.has(key)) continue;
    if (readThresholdRow(effective[key]).kind === 'unreadable' && thresholdScalarText(effective[key]) === null) continue;
    const base = baseKeyOf(key);
    extras.set(base, [...(extras.get(base) || []), rowOf(key, null, ctx)]);
  }

  const sections = [];
  for (const pack of PACK_ORDER) {
    const metas = getPackThresholds(pack);
    const rows = Object.entries(metas).flatMap(([key, meta]) => {
      const row = rowOf(key, meta, ctx);
      const more = extras.get(key) || [];
      extras.delete(key);
      row.covered = more.some((r) => r.state === 'on' || r.state === 'scheduled');
      if (row.state === 'unset' && row.covered) row.state = 'covered';
      return [row, ...more.map((r) => ({ ...r, unit: row.unit }))];
    });
    if (!rows.length) continue;
    const allValued = Object.values(metas).every((meta) => !meta.declared);
    sections.push({
      pack,
      label: RULE_PACK_DATA[pack].label,
      shown: !kinds.length || kinds.includes(pack) || allValued || rows.some((r) => r.own),
      rows,
    });
  }
  const unknown = [...extras.values()].flat();
  if (unknown.length) sections.push({ pack: '', label: '', shown: true, rows: unknown });
  return sections;
}

function unprotectedRows(sections) {
  return sections.filter((s) => s.shown).flatMap((s) => s.rows).filter((row) => row.registered && !row.covered && (
    row.state === 'unset'
    // `value_unparsed`: the exporter serves the default behind the value.
    || (row.state === 'ignored' && row.builtInValue === null && row.reason !== 'value_unparsed')));
}

export { thresholdSections, unprotectedRows, isWritableThreshold };
