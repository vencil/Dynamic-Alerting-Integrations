---
title: "da-tools CLI Playground"
version: v2.9.0
lang: en
---

import React, { useState } from 'react';
import { Copy } from 'lucide-react';
import { useCopyToClipboard } from './_common/hooks/useCopyToClipboard.js';
import { EmptyState } from './_common/components/EmptyState.jsx';
import { DevVersionNote } from './_common/components/DevVersionNote.jsx';
import { REPO_BASE } from './_common/data/repo-links.js';

import { COMMANDS, NETWORK_MODES } from './cli-playground/commands.js';
import { IMAGE, initCommandState, readHashCmd, setFlagValue, usableFlags, buildCommand } from './cli-playground/engine.js';
import { tenantFieldError } from './cli-playground/tenant-fields.js';
const t = window.__t || ((zh, en) => en);

const CLI_REFERENCE = window.__DA_LANG === 'zh'
  ? `${REPO_BASE}/docs/cli-reference.md`
  : `${REPO_BASE}/docs/cli-reference.en.md`;

const CARD = 'bg-[color:var(--da-color-surface)] rounded-xl border border-[color:var(--da-color-surface-border)] p-6';
const INPUT = 'w-full px-3 py-2 rounded-lg border border-[color:var(--da-color-surface-border)] text-sm text-[color:var(--da-color-fg)] bg-[color:var(--da-color-surface)] focus:outline-none focus:ring-2 focus:ring-[color:var(--da-color-focus-ring)]';
const LINK = 'text-[color:var(--da-color-accent)] underline';
const HEADING = 'text-sm font-semibold text-[color:var(--da-color-fg)]';

// What a field takes beyond one value, said once next to its help text.
function fieldNote(field) {
  if (field.list || field.repeat) return t('可填多個，用空白分開；值本身有空白就加引號。', 'Takes several values, separated by spaces; quote a value that has a space in it.');
  if (field.oneOf) return t('同組選項只能用一個。', 'Only one option of this group can be used.');
  return '';
}

// One argument or option. A tenant field that breaks the tenant-id rule is
// marked and says why; the command is still built, so it stays visible there.
function Field({ field, value, onChange }) {
  const id = `cli-field-${field.name}`;
  const error = tenantFieldError(field.name, value, !!(field.list || field.repeat));
  const help = [field.help, fieldNote(field)].filter(Boolean).join(' ');
  const describedBy = [help && `${id}-help`, error && `${id}-error`].filter(Boolean).join(' ') || undefined;
  const label = (
    <span className="font-mono text-sm text-[color:var(--da-color-fg)]">
      {field.name}{field.required && <span className="text-[color:var(--da-color-error-text)]" aria-hidden="true"> *</span>}
    </span>
  );
  const helpText = help && <p id={`${id}-help`} className="text-xs text-[color:var(--da-color-muted)] mt-1">{help}</p>;

  if (field.type === 'checkbox') {
    return (
      <div>
        <label htmlFor={id} className="inline-flex items-center gap-2 cursor-pointer">
          <input id={id} type="checkbox" checked={!!value} aria-describedby={describedBy}
                 onChange={(e) => onChange(e.target.checked)} className="w-4 h-4" />
          {label}
        </label>
        {helpText}
      </div>
    );
  }
  const shared = {
    id, value: value || '', onChange: (e) => onChange(e.target.value), className: INPUT,
    'aria-describedby': describedBy, 'aria-invalid': error ? true : undefined,
    'aria-required': field.required ? true : undefined,
  };
  return (
    <div>
      <label htmlFor={id} className="block mb-1">{label}</label>
      {field.choices && !field.list ? (
        <select {...shared}>
          <option value="">{field.required ? t('請選擇', 'Choose one') : t('不指定', 'Not set')}</option>
          {field.choices.map(c => <option key={c} value={c}>{c}</option>)}
        </select>
      ) : <input type="text" aria-label={field.name} {...shared} />}
      {helpText}
      {error && <p id={`${id}-error`} role="alert" className="mt-1 text-xs text-[color:var(--da-color-error-text)]">{error}</p>}
    </div>
  );
}

function CommandList({ selected, onSelect }) {
  const [query, setQuery] = useState('');
  // A link to a less used command (#cmd=…) opens the whole list.
  const [showAll, setShowAll] = useState(!COMMANDS[selected].popular);
  const q = query.trim().toLowerCase();

  const byCategory = {};
  Object.entries(COMMANDS).forEach(([key, cmd]) => {
    // A search looks through every command, not only the common ones.
    if (q ? !`${key}\n${cmd.description}`.toLowerCase().includes(q) : !(showAll || cmd.popular)) return;
    (byCategory[cmd.category] ??= []).push(key);
  });

  return (
    <nav className={CARD} aria-label={t('命令清單', 'Commands')}>
      <input type="text" value={query} onChange={(e) => setQuery(e.target.value)} className={INPUT}
             placeholder={t('搜尋全部命令…', 'Search all commands…')} aria-label={t('搜尋命令', 'Search commands')} />
      <label className="flex items-center gap-2 my-3 text-sm text-[color:var(--da-color-fg)] cursor-pointer">
        <input type="checkbox" checked={showAll} onChange={(e) => setShowAll(e.target.checked)} className="w-4 h-4" />
        {t(`顯示全部 ${Object.keys(COMMANDS).length} 個命令`, `Show all ${Object.keys(COMMANDS).length} commands`)}
      </label>
      {Object.keys(byCategory).length === 0 && (
        <EmptyState title={t('沒有符合的命令', 'No command matches')} />
      )}
      {Object.entries(byCategory).map(([category, keys]) => (
        <div key={category} className="mb-4">
          <p className="text-xs text-[color:var(--da-color-muted)] mb-1">{category}</p>
          {keys.map(key => (
            <button key={key} onClick={() => onSelect(key)} aria-pressed={selected === key} title={COMMANDS[key].description}
                    className={`block w-full text-left px-3 py-1.5 rounded font-mono text-sm ${selected === key
                      ? 'bg-[color:var(--da-color-accent)] text-[color:var(--da-color-accent-fg)]'
                      : 'text-[color:var(--da-color-fg)] hover:bg-[color:var(--da-color-surface-hover)]'}`}>
              {key}
            </button>
          ))}
        </div>
      ))}
    </nav>
  );
}

export default function CLIPlayground() {
  const [selectedCommand, setSelectedCommand] = useState(readHashCmd);
  const [{ args, flags }, setValues] = useState(() => initCommandState(selectedCommand));
  const [isDocker, setIsDocker] = useState(true);
  const [networkMode, setNetworkMode] = useState('linux');
  const { copied, copy } = useCopyToClipboard();

  const command = COMMANDS[selectedCommand];
  const network = NETWORK_MODES[networkMode];
  const builtCommand = buildCommand({ isDocker, network, selectedCommand, command, args, flags });

  const selectCommand = (key) => {
    setSelectedCommand(key);
    setValues(initCommandState(key));
    window.history.replaceState(null, '', '#cmd=' + key);
  };

  const flagFields = usableFlags(selectedCommand, command, isDocker);
  const required = [
    ...command.args.filter(a => a.required).map(field => ({ field, kind: 'args' })),
    ...flagFields.filter(f => f.required).map(field => ({ field, kind: 'flags' })),
  ];
  const optional = [
    ...command.args.filter(a => !a.required).map(field => ({ field, kind: 'args' })),
    ...flagFields.filter(f => !f.required).map(field => ({ field, kind: 'flags' })),
  ];
  const values = { args, flags };
  const missing = required.some(({ field, kind }) => !values[kind][field.name]);

  const renderField = ({ field, kind }) => (
    <Field key={field.name} field={field} value={values[kind][field.name]}
           onChange={(value) => setValues(prev => (kind === 'args'
             ? { ...prev, args: { ...prev.args, [field.name]: value } }
             : { ...prev, flags: setFlagValue(command, prev.flags, field.name, value) }))} />
  );

  return (
    <div className="min-h-screen bg-[color:var(--da-color-bg)] p-8">
      <div className="max-w-6xl mx-auto">
        <div className="mb-8">
          <h1 className="text-3xl font-bold text-[color:var(--da-color-fg)] mb-2">{t('da-tools CLI 互動場', 'da-tools CLI Playground')}</h1>
          <p className="text-[color:var(--da-color-muted)]">
            {t('選一個命令、填欄位，複製組好的指令到終端機執行。', 'Pick a command, fill in the fields, and copy the line into your terminal.')}
          </p>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6 items-start">
          <CommandList selected={selectedCommand} onSelect={selectCommand} />

          <div className="lg:col-span-2 space-y-6">
            <section className={CARD}>
              <h2 className="text-xl font-semibold font-mono text-[color:var(--da-color-fg)]">{selectedCommand}</h2>
              <p className="text-sm text-[color:var(--da-color-fg)] mt-1">{command.description}</p>
              <p className="text-sm mt-2">
                <a href={`${CLI_REFERENCE}#${selectedCommand}`} target="_blank" rel="noopener noreferrer" className={LINK}>
                  {t('完整說明與輸出範例', 'Full reference and sample output')}
                </a>
              </p>

              <div className="relative mt-4">
                <pre data-testid="built-command" className="p-4 pr-14 rounded-lg text-xs font-mono whitespace-pre-wrap break-words bg-[color:var(--da-color-surface-hover)] text-[color:var(--da-color-fg)] border border-[color:var(--da-color-surface-border)]">{builtCommand}</pre>
                <button onClick={() => copy(builtCommand)} disabled={missing}
                        aria-label={t('複製指令', 'Copy command')} title={t('複製指令', 'Copy command')}
                        className="absolute top-2 right-2 p-2 rounded text-[color:var(--da-color-fg)] bg-[color:var(--da-color-surface)] border border-[color:var(--da-color-surface-border)] disabled:opacity-50 disabled:cursor-not-allowed">
                  <Copy size={16} aria-hidden="true" />
                </button>
              </div>
              <DevVersionNote text={builtCommand} />
              <p role="status" className="mt-2 text-xs text-[color:var(--da-color-muted)]">
                {copied ? t('已複製', 'Copied') : missing ? t('填完必填欄位（*）就能複製。', 'Fill in the required fields (*) to copy.') : ''}
              </p>
            </section>

            {required.length > 0 && (
              <section className={`${CARD} space-y-4`}>
                <h3 className={HEADING}>{t('必填', 'Required')}</h3>
                {required.map(renderField)}
              </section>
            )}

            {command.docsOnly && (
              <section className={CARD}>
                <p className="text-sm text-[color:var(--da-color-fg)]">
                  {t('這個命令底下還有子命令，各有自己的參數。先執行上面的 --help 看清單，或打開完整說明。',
                     'This command has subcommands with options of their own. Run the --help line above to list them, or open the full reference.')}
                </p>
              </section>
            )}

            {flagFields.length < command.flags.length && (
              <section className={CARD} data-testid="plan-only-note">
                <p className="text-sm text-[color:var(--da-color-fg)]">
                  {t('這裡的 Docker 指令只列出改寫計畫，不會改檔案。套用時，Secret 檔要寫到另外掛載的目錄，否則會隨容器一起消失；照',
                     'The Docker line here only prints the plan and changes no file. To apply it, the Secret files need a directory mounted for them, or they are gone with the container: follow the')}{' '}
                  <a href={`${CLI_REFERENCE}#${selectedCommand}`} target="_blank" rel="noopener noreferrer" className={LINK}>
                    {t('CLI 參考的套用步驟', 'steps in the CLI reference')}
                  </a>{t('做。', '.')}
                </p>
              </section>
            )}

            {optional.length > 0 && (
              <details key={selectedCommand} className={CARD} open={required.length === 0 || optional.length <= 6}>
                <summary className={`${HEADING} cursor-pointer`}>{t(`選填（${optional.length}）`, `Optional (${optional.length})`)}</summary>
                <div className="space-y-4 mt-4">{optional.map(renderField)}</div>
              </details>
            )}

            <section className={`${CARD} space-y-3`}>
              <h3 className={HEADING}>{t('在哪裡執行', 'Where it runs')}</h3>
              <div className="flex flex-wrap gap-4 text-sm text-[color:var(--da-color-fg)]">
                <label className="flex items-center gap-2 cursor-pointer">
                  <input type="radio" name="cli-run-mode" checked={isDocker} onChange={() => setIsDocker(true)} className="w-4 h-4" />
                  {t('Docker（不用安裝）', 'Docker (nothing to install)')}
                </label>
                <label className="flex items-center gap-2 cursor-pointer">
                  <input type="radio" name="cli-run-mode" checked={!isDocker} onChange={() => setIsDocker(false)} className="w-4 h-4" />
                  {t('只要 da-tools 指令', 'Just the da-tools line')}
                </label>
              </div>
              {isDocker ? (
                <>
                  <select value={networkMode} onChange={(e) => setNetworkMode(e.target.value)} className={INPUT}
                          aria-label={t('執行環境', 'Environment')}>
                    {Object.entries(NETWORK_MODES).map(([key, mode]) => <option key={key} value={key}>{mode.label}</option>)}
                  </select>
                  <p className="text-xs text-[color:var(--da-color-muted)]">
                    {t('請在你的專案根目錄執行：目前目錄會掛進容器，路徑用相對路徑。', 'Run it from your repository root: the current directory is mounted, so use relative paths.')}{' '}
                    {t('欄位依最新原始碼列出；映像', 'Fields follow the latest source; if the image')}{' '}
                    <code className="font-mono">{IMAGE}</code>{' '}
                    {t('若回報不認得某個選項，用 --help 看它支援哪些。', 'does not recognize an option, run it with --help to see what it supports.')}
                  </p>
                </>
              ) : (
                <p className="text-xs text-[color:var(--da-color-muted)]">
                  {t('適用於 CI 的 da-tools 容器，或你已在 shell 定義 da-tools 函式。', 'For CI jobs that run in the da-tools image, or once you have defined a da-tools shell function.')}{' '}
                  <a href={CLI_REFERENCE} target="_blank" rel="noopener noreferrer" className={LINK}>{t('怎麼定義', 'How to define it')}</a>
                </p>
              )}
            </section>
          </div>
        </div>
      </div>
    </div>
  );
}
