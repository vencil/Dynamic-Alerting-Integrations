---
title: "Tenant Manager — ReceiverFields"
purpose: |
  The fields of one receiver in the routing form (RoutingModal.jsx), drawn
  from the tenant-config schema (_common/data/routing-form.json).

  A credential already stored is never shown: tenant-api answers a marker
  for it, which is sent back unless the field is replaced. A credential is
  given as a reference to a Kubernetes Secret; only the fields the route
  generator takes in the clear also offer a plain value.

  Props: receiver, at (the path its problems are filed under), problems,
  tenantId, disabled, onChange(receiver).
---

import React, { createContext, useContext, useId } from 'react';
import { FORM, fieldsOf, isKept, newRow, secretOf, without } from '../utils/routing-form.js';
import { labelOf, problemText } from '../utils/routing-copy.js';

const t = window.__t || ((zh, en) => en);

const btn = 'px-2 py-1 text-xs rounded-md border border-[color:var(--da-color-surface-border)] disabled:opacity-50';
const input = 'w-full px-2 py-1 text-sm rounded-md border border-[color:var(--da-color-surface-border)] bg-[color:var(--da-color-surface)] disabled:opacity-70';
const muted = 'text-xs text-[color:var(--da-color-muted)]';

// Message bodies: written over several lines more often than not.
const LONG_TEXT = new Set(['title', 'text', 'html', 'description']);

/** What the open form shares with its fields:
 *  memory — what an edit took out, by place, so it can be put back; a Map
 *           renewed whenever the routing is read again (a marker is only good
 *           for the version it was read from);
 *  masked — the caller may not write: a credential is a placeholder text. */
const RoutingForm = createContext({ memory: new Map(), masked: false });

const isSet = () => t('已設定（不顯示）', 'Set (not shown)');

function Problem({ id, reason }) {
  if (!reason) return null;
  return <p id={id} className="text-xs text-[color:var(--da-color-error-text)]" data-testid="invalid">{problemText(reason)}</p>;
}

/** One labelled control; children(props) draws it. */
function Field({ label, name, problem, hint, children }) {
  const id = useId();
  const described = [hint && `${id}-hint`, problem && `${id}-problem`].filter(Boolean).join(' ') || undefined;
  return (
    <div className="mb-2" data-field={name}>
      <label className="block text-sm" htmlFor={id}>{label}</label>
      {children({ id, 'aria-describedby': described, 'aria-invalid': problem ? true : undefined, className: input })}
      {hint && <p id={`${id}-hint`} className={muted}>{hint}</p>}
      <Problem id={`${id}-problem`} reason={problem} />
    </div>
  );
}

function KeyValueRows({ rows, at, problems, disabled, keyLabel, valueLabel, addLabel, onChange }) {
  const edit = (id, patch) => onChange(rows.map((r) => (r.id === id ? { ...r, ...patch } : r)));
  return (
    <div>
      {rows.map((r) => {
        const problem = problems[`${at}.${r.id}.k`] || problems[`${at}.${r.id}.v`];
        const said = problem ? `${at}.${r.id}-problem` : undefined;
        const stored = isKept(r.value);
        return (
          <div key={r.id} className="mb-1">
            <div className="flex items-center gap-2">
              <input className={input} aria-label={keyLabel} value={r.k} disabled={disabled || stored} aria-describedby={said}
                aria-invalid={problems[`${at}.${r.id}.k`] ? true : undefined}
                onChange={(e) => edit(r.id, { k: e.target.value })} />
              <span aria-hidden="true">=</span>
              <input className={input} aria-label={valueLabel} value={stored ? isSet() : String(r.value ?? '')} disabled={disabled || stored} aria-describedby={said}
                aria-invalid={problems[`${at}.${r.id}.v`] ? true : undefined}
                onChange={(e) => edit(r.id, { value: e.target.value })} />
              {!disabled && (
                <button type="button" className={btn} aria-label={t(`移除 ${r.k || '這一列'}`, `Remove ${r.k || 'this row'}`)}
                  onClick={() => onChange(rows.filter((x) => x.id !== r.id))}>✕</button>
              )}
            </div>
            <Problem id={said} reason={problem} />
          </div>
        );
      })}
      {!disabled && <button type="button" className={btn} onClick={() => onChange([...rows, newRow()])}>{addLabel}</button>}
    </div>
  );
}

function SecretField({ field, label, value, at, problems, tenantId, disabled, onChange }) {
  const secret = secretOf(value) || {};
  const plain = field.plaintext && !secretOf(value);
  const group = useId();
  const reason = problems[at] || problems[`${at}.key`] || problems[`${at}.shared`];
  const said = reason ? `${group}-problem` : undefined;
  const set = (patch) => onChange({ secret: { key: '', ...secret, ...patch } });
  return (
    <fieldset className="mb-2" data-field={field.name}>
      <legend className="text-sm">{label}</legend>
      {field.plaintext && !disabled && (
        <div className="flex gap-3 text-xs mb-1">
          <label><input type="radio" name={group} checked={Boolean(plain)} onChange={() => onChange('')} /> {t('直接填', 'Write it here')}</label>
          <label><input type="radio" name={group} checked={!plain} onChange={() => set({})} /> {t('引用 Secret', 'Reference a Secret')}</label>
        </div>
      )}
      {plain ? (
        <input className={input} aria-label={label} value={String(value ?? '')} placeholder={field.example} disabled={disabled}
          aria-describedby={said} aria-invalid={problems[at] ? true : undefined} onChange={(e) => onChange(e.target.value)} />
      ) : (
        <>
          <div className="flex gap-2">
            <input className={input} aria-label={t(`${label}：Secret 的 key`, `${label}: Secret key`)} value={secret.key || ''} disabled={disabled}
              placeholder={t('Secret 的 key', 'Secret key')} aria-describedby={said} aria-invalid={problems[`${at}.key`] || problems[at] ? true : undefined}
              onChange={(e) => set({ key: e.target.value })} />
            <input className={input} aria-label={t(`${label}：共用 Secret 別名（選填）`, `${label}: shared Secret alias (optional)`)} value={secret.shared || ''} disabled={disabled}
              placeholder={t('共用 Secret 別名（選填）', 'Shared Secret alias (optional)')} aria-describedby={said} aria-invalid={problems[`${at}.shared`] ? true : undefined}
              onChange={(e) => set({ shared: e.target.value })} />
          </div>
          <p className={muted}>
            {secret.shared
              ? t('讀平台提供的共用 Secret。', 'Read from the shared Secret the platform provides.')
              : t(`讀這個租戶的 Secret「da-${tenantId}」。這裡只寫引用，不會建立 Secret。`, `Read from this tenant's Secret "da-${tenantId}". Only the reference is written here; the Secret is not created.`)}
          </p>
        </>
      )}
      <Problem id={said} reason={reason} />
    </fieldset>
  );
}

/** A credential that is stored (or masked): said so, never shown. */
function StoredCredential({ name, label, replaceable, disabled, onReplace }) {
  return (
    <div className="mb-2 text-sm" data-field={name} data-testid={`stored-${name}`}>
      {label}{t('：', ': ')}<span className={muted}>{isSet()}</span>
      {!disabled && (
        <button type="button" className={`${btn} ml-2`} aria-label={replaceable ? t(`更換${label}`, `Replace ${label}`) : t(`移除${label}`, `Remove ${label}`)} onClick={onReplace}>
          {replaceable ? t('更換', 'Replace') : t('移除', 'Remove')}
        </button>
      )}
    </div>
  );
}

/** Under a credential taken out by this edit: what a save does, and the way back. */
function TakenOut({ label, empty, onUndo }) {
  return (
    <p className={`mb-2 ${muted}`}>
      {empty && t('原本的值會在儲存後移除。', 'The stored value is removed when you save.')}
      <button type="button" className={`${btn} ml-2`} aria-label={t(`保留原本的${label}`, `Keep the stored ${label}`)} onClick={onUndo}>{t('保留原本的值', 'Keep the stored one')}</button>
    </p>
  );
}

function OneField({ type, ...props }) {
  const { field, value, at, disabled, onChange } = props;
  const { kind, name } = field;
  const drop = () => onChange(undefined);
  const { memory, masked } = useContext(RoutingForm);
  const place = `${at}:${type}`;
  const isStored = (v) => v !== undefined && v !== null && (kind === 'opaque' || (field.credential && (isKept(v) || (masked && v !== ''))));
  if (isStored(value)) {
    return (
      <StoredCredential name={name} label={labelOf(name)} replaceable={kind !== 'opaque'} disabled={disabled}
        onReplace={() => { memory.set(place, value); drop(); }} />
    );
  }
  if (memory.has(place) && !disabled) {
    const undo = <TakenOut label={labelOf(name)} empty={value === undefined} onUndo={() => onChange(memory.get(place))} />;
    return <>{kind === 'opaque' ? <span className="text-sm">{labelOf(name)}</span> : <FieldInput {...props} />}{undo}</>;
  }
  return kind === 'opaque' ? null : <FieldInput {...props} />;
}

/** The control of one field that is written here. */
function FieldInput({ field, value, at, problems, tenantId, disabled, required, onChange }) {
  const { kind, name } = field;
  const label = labelOf(name) + (required ? ' *' : '');
  const problem = problems[at];
  const drop = () => onChange(undefined);
  if (kind === 'secret') {
    return <SecretField field={field} label={label} value={value} at={at} problems={problems} tenantId={tenantId} disabled={disabled} onChange={onChange} />;
  }
  if (kind === 'map') {
    const rows = (value && value.rows) || [];
    return (
      <fieldset className="mb-2" data-field={name}>
        <legend className="text-sm">{label}</legend>
        <KeyValueRows rows={rows} at={at} problems={problems} disabled={disabled} keyLabel={t('標頭名稱', 'Header name')} valueLabel={t('標頭內容', 'Header value')}
          addLabel={t('+ 新增標頭', '+ Add a header')} onChange={(next) => (next.length ? onChange({ rows: next }) : drop())} />
      </fieldset>
    );
  }
  return (
    <Field label={label} name={name} problem={problem} hint={kind === 'list' ? t('一行一個', 'One per line') : undefined}>
      {(props) => {
        if (kind === 'bool') {
          return (
            <select {...props} value={typeof value === 'boolean' ? String(value) : ''} disabled={disabled}
              onChange={(e) => (e.target.value ? onChange(e.target.value === 'true') : drop())}>
              <option value="">{field.default ? t('預設（是）', 'Default (yes)') : t('預設（否）', 'Default (no)')}</option>
              <option value="true">{t('是', 'Yes')}</option>
              <option value="false">{t('否', 'No')}</option>
              {value !== undefined && value !== null && typeof value !== 'boolean' && <option value="">{t(`${String(value)}（不是有效的值）`, `${String(value)} (not a valid value)`)}</option>}
            </select>
          );
        }
        if (kind === 'list') {
          return (
            <textarea {...props} rows={2} value={value && value.list !== undefined ? value.list : String(value ?? '')} placeholder={field.example} disabled={disabled}
              onChange={(e) => (e.target.value ? onChange({ list: e.target.value }) : drop())} />
          );
        }
        // A one-line box drops line breaks, and a message template may have them.
        const Control = LONG_TEXT.has(name) || String(value ?? '').includes('\n') ? 'textarea' : 'input';
        return (
          <Control {...props} value={String(value ?? '')} placeholder={field.example} disabled={disabled}
            onChange={(e) => (e.target.value ? onChange(e.target.value) : drop())} />
        );
      }}
    </Field>
  );
}

function ReceiverFields({ receiver, at, problems, tenantId, disabled, onChange }) {
  const spec = FORM.receivers[receiver.type];
  const oneOf = spec ? spec.exactlyOneOf.flat() : [];
  const needed = (f) => spec.required.includes(f.name);
  const { memory } = useContext(RoutingForm);
  // Each type's fields are remembered, so that choosing it again loses nothing.
  const setType = (type) => {
    memory.set(`${at}@${receiver.type}`, receiver);
    onChange(memory.get(`${at}@${type}`) || { type });
  };
  const set = (name, value) => onChange(value === undefined ? without(receiver, name) : { ...receiver, [name]: value });
  const draw = (f) => (
    <OneField key={f.name} field={f} type={receiver.type} value={receiver[f.name]} at={`${at}.${f.name}`} problems={problems} tenantId={tenantId}
      disabled={disabled} required={needed(f)} onChange={(v) => set(f.name, v)} />
  );
  const main = spec ? fieldsOf(receiver.type).filter((f) => needed(f) || oneOf.includes(f.name)) : [];
  const rest = spec ? fieldsOf(receiver.type).filter((f) => !main.includes(f)) : [];
  return (
    <div>
      <Field label={t('送到', 'Send to')} name="type" problem={problems[`${at}.type`]}>
        {(props) => (
          <select {...props} value={receiver.type || ''} disabled={disabled} onChange={(e) => setType(e.target.value)}>
            <option value="">{t('請選擇…', 'Choose…')}</option>
            {Object.keys(FORM.receivers).map((type) => <option key={type} value={type}>{type}</option>)}
            {receiver.type && !spec && <option value={receiver.type}>{String(receiver.type)}</option>}
          </select>
        )}
      </Field>
      {oneOf.length > 0 && <p className={muted}>{t(`${oneOf.map(labelOf).join('、')}：填一個。`, `${oneOf.map(labelOf).join(' or ')}: fill in one.`)}</p>}
      {main.map(draw)}
      {rest.length > 0 && (
        <details className="mb-2" open={rest.some((f) => receiver[f.name] !== undefined || memory.has(`${at}.${f.name}:${receiver.type}`)) || undefined}>
          <summary className="text-sm cursor-pointer">{t('其他選項', 'More options')}</summary>
          <div className="pl-3 pt-1">
            {rest.map(draw)}
            {rest.some((f) => f.kind === 'opaque') && receiver.http_config === undefined && (
              <p className={muted}>{t('要用帳密、TLS 或 proxy 連線（http_config），請直接改租戶檔。', 'For authentication, TLS or a proxy (http_config), edit the tenant file.')}</p>
            )}
          </div>
        </details>
      )}
    </div>
  );
}

export { Field, KeyValueRows, Problem, ReceiverFields, RoutingForm };
