---
title: "Tenant Manager — RoutingFields"
purpose: |
  The body of the routing form (RoutingModal.jsx) once a tenant writes its
  own: the main receiver, the timings, and the two lists that send some
  alerts elsewhere. A key the tenant does not write shows what it inherits,
  as the route generator merged it; a list the tenant writes replaces the
  inherited one whole.

  Props: keys (the draft's), inherited (null when unknown), problems,
  tenantId, disabled, onChange(keys).
---

import React, { useContext, useId } from 'react';
import { TIMING_GUARDRAILS } from '../../_common/validation/constants.js';
import { TIMINGS, newOverride, newRoute, receiverSummary, without } from '../utils/routing-form.js';
import { labelOf } from '../utils/routing-copy.js';
import { Field, KeyValueRows, Problem, ReceiverFields, RoutingForm } from './ReceiverFields.jsx';

const t = window.__t || ((zh, en) => en);

const btn = 'px-2 py-1 text-xs rounded-md border border-[color:var(--da-color-surface-border)] disabled:opacity-50';
const muted = 'text-xs text-[color:var(--da-color-muted)]';
const box = 'p-3 mb-3 rounded-md border border-[color:var(--da-color-surface-border)]';

function seconds(n) {
  if (n % 3600 === 0) return `${n / 3600}h`;
  return n % 60 === 0 ? `${n / 60}m` : `${n}s`;
}
const range = (name) => {
  const g = TIMING_GUARDRAILS[name];
  return t(`範圍 ${seconds(g.min)}–${seconds(g.max)}，例如 5m`, `From ${seconds(g.min)} to ${seconds(g.max)}, for example 5m`);
};

/** What the tenant gets without writing this key. */
function inheritedText(name, inherited) {
  if (!inherited) return t('看不到沿用的值', 'The inherited value is not known');
  const v = inherited[name];
  if (v === undefined || v === null || (Array.isArray(v) && !v.length)) return t('沿用：沒有設定', 'Inherited: not set');
  if (name === 'receiver') return t(`沿用：${receiverSummary(v)}`, `Inherited: ${receiverSummary(v)}`);
  if (name === 'overrides' || name === 'routes') return t(`沿用：${v.length} 條`, `Inherited: ${v.length}`);
  return t(`沿用：${String(v)}`, `Inherited: ${String(v)}`);
}

/** One key: its own value (children) or what is inherited, and the switch. */
function Inheritable({ name, keys, inherited, disabled, start, onChange, children }) {
  const own = name in keys;
  const label = labelOf(name);
  const headingId = useId();
  const { memory } = useContext(RoutingForm);
  return (
    <section className={box} aria-labelledby={headingId} data-testid={`routing-${name}`} data-own={own}>
      <div className="flex flex-wrap items-center gap-2 mb-1">
        <h3 id={headingId} className="text-sm font-semibold grow">{label}</h3>
        {!own && <span className={muted}>{inheritedText(name, inherited)}</span>}
        {own && keys[name] === null && <span className={muted}>{t('明確不設（不沿用）', 'Explicitly not set (not inherited)')}</span>}
        {!disabled && (own ? (
          <button type="button" className={btn} aria-label={t(`${label}用回沿用`, `Inherit ${label}`)} onClick={() => { memory.set(name, keys[name]); onChange(without(keys, name)); }}>{t('用回沿用', 'Inherit')}</button>
        ) : (
          <button type="button" className={btn} aria-label={t(`自訂${label}`, `Customize ${label}`)} onClick={() => onChange({ ...keys, [name]: memory.get(name) || start() })}>{t('自訂', 'Customize')}</button>
        ))}
      </div>
      {own && keys[name] !== null && children}
    </section>
  );
}

/** group_by and the timings of one entry of a list: blank = as the main route. */
function EntryTimings({ value, at, problems, disabled, onChange }) {
  const set = (name, v) => onChange(v === undefined ? without(value, name) : { ...value, [name]: v });
  const names = ['group_by', ...TIMINGS];
  return (
    <details className="mb-1" open={names.some((n) => n in value) || undefined}>
      <summary className="text-sm cursor-pointer">{t('時間與合併（空白 = 跟主要路由一樣）', 'Timing and grouping (blank = as the main route)')}</summary>
      <div className="pl-3 pt-1">
        <Field label={labelOf('group_by')} name="group_by" hint={t('一行一個', 'One per line')}>
          {(props) => <textarea {...props} placeholder="alertname" rows={2} disabled={disabled} value={value.group_by ? value.group_by.list ?? String(value.group_by) : ''}
            onChange={(e) => set('group_by', e.target.value ? { list: e.target.value } : undefined)} />}
        </Field>
        {TIMINGS.map((name) => (
          <Field key={name} label={labelOf(name)} name={name} problem={problems[`${at}.${name}`]} hint={range(name)}>
            {(props) => <input {...props} placeholder="5m" disabled={disabled} value={String(value[name] ?? '')} onChange={(e) => set(name, e.target.value || undefined)} />}
          </Field>
        ))}
      </div>
    </details>
  );
}

function OverrideMatch({ value, problem, disabled, onChange }) {
  const id = useId();
  const kinds = ['alertname', 'metric_group'].filter((k) => k in value);
  const both = kinds.length === 2; // written so in the file: show both, one has to go
  const said = problem ? `${id}-problem` : undefined;
  const label = t('哪些告警', 'Which alerts');
  const rest = without(without(value, 'alertname'), 'metric_group');
  return (
    <fieldset className="mb-2">
      <legend className="text-sm">{label}</legend>
      {(kinds.length ? kinds : ['alertname']).map((kind) => (
        <div key={kind} className="flex gap-2 mb-1">
          <select className="px-2 py-1 text-sm rounded-md border border-[color:var(--da-color-surface-border)] bg-[color:var(--da-color-surface)]"
            aria-label={t('用什麼比對', 'Match on')} value={kind} disabled={disabled || both} onChange={(e) => onChange({ [e.target.value]: value[kind] || '', ...rest })}>
            {['alertname', 'metric_group'].map((k) => <option key={k} value={k}>{labelOf(k)}</option>)}
          </select>
          <input className="w-full px-2 py-1 text-sm font-mono rounded-md border border-[color:var(--da-color-surface-border)] bg-[color:var(--da-color-surface)]"
            aria-label={labelOf(kind)} value={String(value[kind] ?? '')} disabled={disabled} aria-describedby={said} aria-invalid={problem ? true : undefined}
            onChange={(e) => onChange({ ...value, [kind]: e.target.value })} />
          {both && !disabled && (
            <button type="button" className={btn} aria-label={t(`移除${labelOf(kind)}`, `Remove ${labelOf(kind)}`)} onClick={() => onChange(without(value, kind))}>✕</button>
          )}
        </div>
      ))}
      <Problem id={said} reason={problem} />
    </fieldset>
  );
}

function RouteMatch({ value, at, problems, disabled, onChange }) {
  return (
    <fieldset className="mb-2">
      <legend className="text-sm">{t('label 全部符合時', 'When every label equals')}</legend>
      <KeyValueRows rows={(value.match && value.match.rows) || []} at={`${at}.match`} problems={problems} disabled={disabled}
        keyLabel={t('label 名稱', 'Label name')} valueLabel={t('label 值', 'Label value')} addLabel={t('+ 新增 label', '+ Add a label')}
        onChange={(rows) => onChange({ ...value, match: { rows } })} />
      <Problem reason={problems[`${at}.match`]} />
    </fieldset>
  );
}

/** overrides or routes, in the order they are tried. */
function EntryList({ name, entries, problems, tenantId, disabled, onChange }) {
  const swap = (i, j) => {
    const next = [...entries];
    [next[i], next[j]] = [next[j], next[i]];
    onChange(next);
  };
  const add = name === 'overrides' ? newOverride : newRoute;
  return (
    <>
      <p className={`${muted} mb-2`}>{t('由上往下比對，第一條符合的生效。', 'Tried from top to bottom; the first match is used.')}</p>
      <ol>
        {entries.map(({ id, raw, value }, i) => {
          const at = `${name}.${id}`;
          const edit = (v) => onChange(entries.map((e) => (e.id === id ? { id, value: v } : e)));
          const n = i + 1;
          return (
            <li key={id} className={box} data-testid={`${name}-${i}`}>
              <div className="flex items-center gap-2 mb-1">
                <span className="text-sm font-semibold grow">{t(`第 ${n} 條`, `Entry ${n}`)}</span>
                {!disabled && (
                  <>
                    <button type="button" className={btn} aria-label={t(`第 ${n} 條上移`, `Move entry ${n} up`)} disabled={i === 0} onClick={() => swap(i, i - 1)}>↑</button>
                    <button type="button" className={btn} aria-label={t(`第 ${n} 條下移`, `Move entry ${n} down`)} disabled={n === entries.length} onClick={() => swap(i, i + 1)}>↓</button>
                    <button type="button" className={btn} aria-label={t(`移除第 ${n} 條`, `Remove entry ${n}`)} onClick={() => onChange(entries.filter((e) => e.id !== id))}>✕</button>
                  </>
                )}
              </div>
              {!value && <p className="text-sm">{t('這一條的寫法不能在這裡編輯：', 'This entry cannot be edited here: ')}<code>{JSON.stringify(raw)}</code></p>}
              {value && (
                <>
                  {name === 'overrides'
                    ? <OverrideMatch value={value} problem={problems[`${at}.match`]} disabled={disabled} onChange={edit} />
                    : <RouteMatch value={value} at={at} problems={problems} disabled={disabled} onChange={edit} />}
                  <ReceiverFields receiver={value.receiver} at={`${at}.receiver`} problems={problems} tenantId={tenantId} disabled={disabled}
                    onChange={(receiver) => edit({ ...value, receiver })} />
                  <EntryTimings value={value} at={at} problems={problems} disabled={disabled} onChange={edit} />
                </>
              )}
            </li>
          );
        })}
      </ol>
      {!disabled && <button type="button" className={btn} onClick={() => onChange([...entries, add()])}>{t(`+ 新增一條（${labelOf(name)}）`, `+ Add an entry (${labelOf(name)})`)}</button>}
    </>
  );
}

function RoutingFields({ keys, inherited, problems, tenantId, disabled, onChange }) {
  const set = (name, value) => onChange({ ...keys, [name]: value });
  const row = { keys, inherited, disabled, onChange };
  return (
    <>
      <Inheritable {...row} name="receiver" start={() => ({ type: '' })}>
        {keys.receiver && <ReceiverFields receiver={keys.receiver} at="receiver" problems={problems} tenantId={tenantId} disabled={disabled} onChange={(v) => set('receiver', v)} />}
      </Inheritable>
      {['overrides', 'routes'].map((name) => (
        <Inheritable key={name} {...row} name={name} start={() => [name === 'overrides' ? newOverride() : newRoute()]}>
          {inherited && Array.isArray(inherited[name]) && inherited[name].length > 0 && (
            <p className={muted}>{t(`這裡的內容會整份取代沿用的 ${inherited[name].length} 條。`, `This replaces the ${inherited[name].length} inherited as a whole.`)}</p>
          )}
          {Array.isArray(keys[name])
            ? <EntryList name={name} entries={keys[name]} problems={problems} tenantId={tenantId} disabled={disabled} onChange={(v) => set(name, v)} />
            : <code className="text-sm">{JSON.stringify(keys[name])}</code>}
        </Inheritable>
      ))}
      {TIMINGS.map((name) => (
        <Inheritable key={name} {...row} name={name} start={() => ''}>
          <Field label={t('時間', 'Duration')} name={name} problem={problems[name]} hint={range(name)}>
            {(props) => <input {...props} placeholder="5m" disabled={disabled} value={String(keys[name] ?? '')} onChange={(e) => set(name, e.target.value)} />}
          </Field>
        </Inheritable>
      ))}
      <Inheritable {...row} name="group_by" start={() => ({ list: '' })}>
        <Field label={t('label 名稱', 'Label names')} name="group_by" hint={t('一行一個', 'One per line')}>
          {(props) => <textarea {...props} placeholder="alertname" rows={2} disabled={disabled} value={keys.group_by ? keys.group_by.list ?? String(keys.group_by) : ''}
            onChange={(e) => set('group_by', { list: e.target.value })} />}
        </Field>
      </Inheritable>
    </>
  );
}

export { RoutingFields };
