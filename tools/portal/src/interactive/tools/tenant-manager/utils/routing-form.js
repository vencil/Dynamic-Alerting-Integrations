/**
 * What the routing form edits, without React: the answer of GET
 * /tenants/{id}/routing as a draft, the draft as the body of a PUT, and what
 * in it is not filled in yet.
 *
 * Receiver types and their fields come from the tenant-config schema
 * (_common/data/routing-form.json). Whether a routing is acceptable — the
 * domain policy, the allowed hosts, the profiles — is the route generator's
 * to say when it is saved; only empty or misshapen fields are found here.
 *
 * Draft: { profile, mode, off, keys }. mode is `inherit` (no _routing),
 * `custom` (keys is the _routing) or `off` (off is the text written). A key
 * absent from keys is inherited. Lists, maps, overrides and routes are held
 * as text or rows with an id, so a half-typed row has somewhere to be; a
 * value of a shape the form does not draw is kept as it is and sent back.
 */
import FORM from '../../_common/data/routing-form.json';
import { parseDuration, isPlainMap } from '../../_common/validation/yaml-parser.js';

const TIMINGS = ['group_wait', 'group_interval', 'repeat_interval'];
const DISABLE = 'disable';

let lastId = 0;
const newId = () => `r${++lastId}`;
const without = (o, key) => Object.fromEntries(Object.entries(o).filter(([k]) => k !== key));

const fieldsOf = (type) => (FORM.receivers[type] ? FORM.receivers[type].fields : []);
const isKept = (v) => isPlainMap(v) && typeof v.kept === 'string';
const secretOf = (v) => (isPlainMap(v) && isPlainMap(v.secret) ? v.secret : null);

const listDraft = (v) => (Array.isArray(v) && v.every((x) => typeof x === 'string') ? { list: v.join('\n') } : v);
const listOut = (v) => (isPlainMap(v) && typeof v.list === 'string'
  ? v.list.split('\n').map((s) => s.trim()).filter(Boolean) : v);
const mapDraft = (v) => (isPlainMap(v) && !isKept(v)
  ? { rows: Object.entries(v).map(([k, value]) => ({ id: newId(), k, value })) } : v);
const mapOut = (v) => (isPlainMap(v) && Array.isArray(v.rows)
  ? Object.fromEntries(v.rows.map((r) => [r.k.trim(), r.value])) : v);

function mapFields(receiver, list, map, secret) {
  if (!isPlainMap(receiver)) return receiver;
  const kinds = new Map(fieldsOf(receiver.type).map((f) => [f.name, f.kind]));
  const convert = { list, map, secret };
  return Object.fromEntries(Object.entries(receiver)
    .map(([k, v]) => [k, convert[kinds.get(k)] ? convert[kinds.get(k)](v) : v])
    .filter(([, v]) => v !== undefined));
}
const same = (v) => v;
const receiverDraft = (r) => mapFields(isPlainMap(r) ? r : { type: '' }, listDraft, mapDraft, same);
// A Secret reference with nothing filled in is a field not set.
const secretOut = (v) => {
  const s = secretOf(v);
  if (!s) return v === '' ? undefined : v;
  const out = Object.fromEntries(Object.entries(s).filter(([, x]) => x !== ''));
  return Object.keys(out).length ? { secret: out } : undefined;
};
const receiverOut = (r) => mapFields(r, listOut, mapOut, secretOut);

function entryDraft(entry) {
  if (!isPlainMap(entry)) return { id: newId(), raw: entry };
  const value = { ...entry, receiver: receiverDraft(entry.receiver) };
  if ('group_by' in value) value.group_by = listDraft(value.group_by);
  if ('match' in value) value.match = mapDraft(value.match);
  return { id: newId(), value };
}
function entryOut({ raw, value }) {
  if (!value) return raw;
  const out = { ...value, receiver: receiverOut(value.receiver) };
  if ('group_by' in out) out.group_by = listOut(out.group_by);
  if ('match' in out) out.match = mapOut(out.match);
  return out;
}

function keysDraft(routing) {
  return Object.fromEntries(Object.entries(routing).map(([k, v]) => {
    if (k === 'receiver') return [k, receiverDraft(v)];
    if (k === 'group_by') return [k, listDraft(v)];
    if ((k === 'overrides' || k === 'routes') && Array.isArray(v)) return [k, v.map(entryDraft)];
    return [k, v];
  }));
}

/** The draft of what GET answered. */
function toDraft({ profile, routing }) {
  const custom = isPlainMap(routing);
  const none = routing === null || routing === undefined;
  let mode = 'off';
  if (none) mode = 'inherit';
  if (custom) mode = 'custom';
  return { profile: profile || '', mode, off: custom || none ? DISABLE : routing, keys: custom ? keysDraft(routing) : {} };
}

/** The body of the PUT that writes this draft. */
function toBody({ profile, mode, off, keys }) {
  const body = { profile: profile || null, routing: null };
  if (mode === 'off') body.routing = off;
  if (mode === 'custom' && Object.keys(keys).length) {
    body.routing = Object.fromEntries(Object.entries(keys).map(([k, v]) => {
      if (k === 'receiver') return [k, receiverOut(v)];
      if (k === 'group_by') return [k, listOut(v)];
      if ((k === 'overrides' || k === 'routes') && Array.isArray(v)) return [k, v.map(entryOut)];
      return [k, v];
    }));
  }
  return body;
}

/** One text per meaning: the order keys were written in is not a change. */
function canonical(v) {
  if (Array.isArray(v)) return v.map(canonical);
  if (!isPlainMap(v)) return v;
  return Object.fromEntries(Object.keys(v).sort().map((k) => [k, canonical(v[k])]));
}
const bodyText = (draft) => JSON.stringify(canonical(toBody(draft)));

/** What the tenant gets for the keys it does not write, or null when unknown. */
function inheritedOf(effective, profile) {
  if (!effective) return null;
  if (!profile) return effective.inherited || {};
  const found = (effective.profiles || []).find((p) => p.name === profile);
  return found ? found.inherited || {} : null;
}

function rowsProblems(rows, at, isKey, out) {
  const seen = new Set();
  for (const r of rows) {
    const k = r.k.trim();
    if (!isKey(k)) out[`${at}.${r.id}.k`] = 'label';
    else if (seen.has(k)) out[`${at}.${r.id}.k`] = 'duplicate';
    seen.add(k);
    if (r.value === '') out[`${at}.${r.id}.v`] = 'required';
  }
}

function secretProblems(field, value, at, out) {
  const s = secretOf(value);
  if (s) {
    if (s.key ? !new RegExp(FORM.secretKeyPattern).test(s.key) : s.shared) out[`${at}.key`] = s.key ? 'secret_key' : 'required';
    if (s.shared && !new RegExp(FORM.sharedAliasPattern).test(s.shared)) out[`${at}.shared`] = 'secret_shared';
  } else if (typeof value === 'string' && value !== '' && field.pattern && !new RegExp(field.pattern).test(value)) {
    out[at] = 'format';
  }
}

function receiverProblems(receiver, at, out) {
  const spec = FORM.receivers[receiver.type];
  if (!spec) {
    // A type written that this form does not know is the generator's to judge.
    if (!receiver.type) out[`${at}.type`] = 'required';
    return;
  }
  const sent = receiverOut(receiver);
  const isSet = (name) => sent[name] !== undefined && sent[name] !== null && sent[name] !== ''
    && !(Array.isArray(sent[name]) && !sent[name].length);
  for (const name of spec.required) if (!isSet(name)) out[`${at}.${name}`] = 'required';
  for (const group of spec.exactlyOneOf) {
    if (group.filter(isSet).length !== 1) out[`${at}.${group[0]}`] = 'exactly_one';
  }
  for (const field of spec.fields) {
    const value = receiver[field.name];
    const here = `${at}.${field.name}`;
    if (field.kind === 'secret') secretProblems(field, value, here, out);
    if (field.kind === 'text' && typeof value === 'string' && value && field.pattern && !new RegExp(field.pattern).test(value)) out[here] = 'format';
    if (field.kind === 'map' && isPlainMap(value) && value.rows) rowsProblems(value.rows, here, Boolean, out);
  }
}

function sharedProblems(value, at, out) {
  for (const k of TIMINGS) {
    if (typeof value[k] !== 'string') continue;
    if (value[k] === '') out[`${at}${k}`] = 'required';
    else if (parseDuration(value[k]) === null) out[`${at}${k}`] = 'duration';
  }
}

/** What is not filled in yet: { path: reason }. */
function draftProblems(draft) {
  const out = {};
  if (draft.mode !== 'custom') return out;
  const { receiver, overrides, routes } = draft.keys;
  if (receiver) receiverProblems(receiver, 'receiver', out);
  sharedProblems(draft.keys, '', out);
  for (const { id, value } of Array.isArray(overrides) ? overrides : []) {
    if (!value) continue;
    const at = `overrides.${id}`;
    if (Boolean(value.alertname) === Boolean(value.metric_group)) out[`${at}.match`] = 'exactly_one';
    receiverProblems(value.receiver, `${at}.receiver`, out);
    sharedProblems(value, `${at}.`, out);
  }
  for (const { id, value } of Array.isArray(routes) ? routes : []) {
    if (!value) continue;
    const at = `routes.${id}`;
    const rows = value.match && value.match.rows;
    if (!rows || !rows.length) out[`${at}.match`] = 'required';
    else rowsProblems(rows, `${at}.match`, (k) => new RegExp(FORM.labelPattern).test(k), out);
    receiverProblems(value.receiver, `${at}.receiver`, out);
    sharedProblems(value, `${at}.`, out);
  }
  return out;
}

/** The parts of a receiver that carry no credential, for a one-line summary. */
function receiverSummary(receiver) {
  if (!isPlainMap(receiver)) return '';
  const shown = fieldsOf(receiver.type).filter((f) => !f.credential && (f.kind === 'text' || f.kind === 'list'))
    .map((f) => receiver[f.name]).filter((v) => typeof v === 'string' || Array.isArray(v)).map(String);
  return [receiver.type, ...shown].join(' · ');
}

const newOverride = () => ({ id: newId(), value: { alertname: '', receiver: { type: '' } } });
const newRoute = () => ({ id: newId(), value: { match: { rows: [newRow()] }, receiver: { type: '' } } });
const newRow = () => ({ id: newId(), k: '', value: '' });

export {
  FORM, TIMINGS, bodyText, draftProblems, fieldsOf, inheritedOf, isKept, newOverride, newRoute, newRow,
  receiverSummary, secretOf, toBody, toDraft, without,
};
