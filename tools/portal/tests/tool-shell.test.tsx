/**
 * ToolShell (_common/shell/): the page header, the one capability banner,
 * the confirmation dialog and the undo toast every tool gets from
 * entries/mount-tool.jsx.
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, fireEvent, act, waitFor, within } from '@testing-library/react';
import { useState } from 'react';
import { ToolShell } from '../src/interactive/tools/_common/shell/ToolShell.jsx';
import {
  useCapabilities, useReportCapability, useConfirm, useUndoToast,
} from '../src/interactive/tools/_common/shell/shell-context.js';

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  delete (window as any).__daChrome;
  delete (window as any).__FLOW_NAME;
});

function Reporter({ cap }: { cap: any }) {
  useReportCapability(cap);
  const { mode, canWrite, describedBy } = useCapabilities();
  return (
    <button type="button" disabled={!canWrite} aria-describedby={describedBy} data-mode={String(mode)}>
      Save
    </button>
  );
}

describe('ToolShell header', () => {
  it('puts the back link and the tool name in the header, not over the title', () => {
    render(<ToolShell title={{ en: 'Tenant Manager', zh: '租戶管理器' }}><h1>Tool</h1></ToolShell>);
    const header = screen.getByTestId('tool-shell-header');
    const back = screen.getByRole('link', { name: 'All tools' });
    expect(header).toContainElement(back);
    expect(back.getAttribute('href')).toBe('../interactive/index.html');
    expect(back.style.position).toBe('');
    expect(screen.getByText('Tenant Manager')).toHaveAttribute('aria-current', 'page');
    // The header comes before the tool in document order.
    expect(header.compareDocumentPosition(screen.getByRole('heading', { name: 'Tool' })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it.each([
    ['en', 'Docs', 'Tools', 'https://vencil.github.io/Dynamic-Alerting-Integrations/en/'],
    ['zh', '文件', '工具', 'https://vencil.github.io/Dynamic-Alerting-Integrations/'],
  ])('links the docs site in the page\'s language and marks Tools as the current area — page in %s', (lang, docs, tools, href) => {
    (window as any).__DA_LANG = lang;
    (window as any).__t = (zh: string, en: string) => (lang === 'zh' ? zh : en);
    try {
      render(<ToolShell title="X"><div /></ToolShell>);
      const areas = within(document.querySelector('.da-area-nav') as HTMLElement).getAllByRole('link');
      expect(areas[0].getAttribute('href')).toBe(href);
      expect(areas[1].getAttribute('href')).toBe('../interactive/index.html');
      expect(areas.map((a) => a.getAttribute('aria-current'))).toEqual([null, 'true']);
      expect(areas.map((a) => a.textContent)).toEqual([docs, tools]);
    } finally {
      delete (window as any).__DA_LANG;
      delete (window as any).__t;
    }
  });

  it('the buttons run the loader functions', () => {
    const chrome = { toggleLang: vi.fn(), cycleTheme: vi.fn(() => 'dark'), showShortcuts: vi.fn() };
    (window as any).__daChrome = chrome;
    render(<ToolShell title="X"><div /></ToolShell>);
    fireEvent.click(screen.getByRole('button', { name: /keyboard shortcuts/ }));
    fireEvent.click(screen.getByRole('button', { name: '中文 – 切換成中文' }));
    fireEvent.click(screen.getByRole('button', { name: /^Theme:/ }));
    expect(chrome.showShortcuts).toHaveBeenCalledTimes(1);
    expect(chrome.toggleLang).toHaveBeenCalledTimes(1);
    expect(chrome.cycleTheme).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('button', { name: /^Theme: dark/ })).toBeInTheDocument();
  });

  it.each([
    ['en', '中文'],
    ['zh', 'EN'],
  ])('the language button\'s name starts with the text it shows (WCAG 2.5.3) — page in %s', (lang, shown) => {
    (window as any).__DA_LANG = lang;
    try {
      render(<ToolShell title="X"><div /></ToolShell>);
      const btn = document.getElementById('lang-toggle')!;
      expect(btn.textContent).toBe(shown);
      expect(btn.getAttribute('aria-label')!.startsWith(shown)).toBe(true);
    } finally {
      delete (window as any).__DA_LANG;
    }
  });

  it('follows a theme change made elsewhere (the d key)', () => {
    render(<ToolShell title="X"><div /></ToolShell>);
    act(() => { window.dispatchEvent(new CustomEvent('da:themechange', { detail: 'light' })); });
    expect(screen.getByRole('button', { name: /^Theme: light/ })).toBeInTheDocument();
  });

  it('in a guided flow the back link ends the flow', () => {
    (window as any).__FLOW_NAME = 'onboarding';
    render(<ToolShell title="X"><div /></ToolShell>);
    expect(screen.getByRole('link', { name: 'Exit flow' })).toBeInTheDocument();
  });
});

describe('capability banner', () => {
  it('shows nothing and allows writing when the tool reports nothing', () => {
    render(<ToolShell title="X"><Reporter cap={null} /></ToolShell>);
    expect(screen.queryByTestId('capability-banner')).toBeNull();
    expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled();
  });

  it.each([
    ['live', /Live data/, true],
    ['readonly', /Read-only/, false],
    ['offline', /Offline data/, false],
    ['demo', /Demo data/, false],
  ])('%s: one banner, and writes %s', (mode, text, writes) => {
    render(<ToolShell title="X"><Reporter cap={{ mode, reasons: ['because A', 'because B'] }} /></ToolShell>);
    const banners = screen.getAllByTestId('capability-banner');
    expect(banners).toHaveLength(1);
    expect(banners[0]).toHaveAttribute('data-mode', mode);
    expect(banners[0]).toHaveTextContent(text);
    // The reasons are folded under Details.
    expect(banners[0].querySelector('details')).toHaveTextContent('because B');
    const save = screen.getByRole('button', { name: 'Save' });
    if (writes) {
      expect(save).toBeEnabled();
      expect(save).not.toHaveAttribute('aria-describedby');
    } else {
      expect(save).toBeDisabled();
      expect(save.getAttribute('aria-describedby')).toBe(banners[0].id);
    }
  });

  it('drops the banner when the reporting tool unmounts', () => {
    function Toggle() {
      const [on, setOn] = useState(true);
      return <>{on && <Reporter cap={{ mode: 'offline', reasons: [] }} />}<button onClick={() => setOn(false)}>hide</button></>;
    }
    render(<ToolShell title="X"><Toggle /></ToolShell>);
    expect(screen.getByTestId('capability-banner')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'hide' }));
    expect(screen.queryByTestId('capability-banner')).toBeNull();
  });

  it('outside a ToolShell: no banner, writes allowed', () => {
    render(<Reporter cap={{ mode: 'demo', reasons: [] }} />);
    expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled();
  });
});

function Asker({ tone, onAnswer }: { tone: 'danger' | 'default'; onAnswer: (ok: boolean) => void }) {
  const confirm = useConfirm();
  return (
    <button type="button" onClick={async () => onAnswer(await confirm({
      tone, title: 'Delete group "g"?', body: 'Body text', consequence: 'Removed at once.', confirmLabel: 'Delete group',
    }))}>
      Ask
    </button>
  );
}

describe('ConfirmDialog via useConfirm()', () => {
  it('danger: focus on Cancel, says the consequence, verb on the button; confirm resolves true', async () => {
    const onAnswer = vi.fn();
    render(<ToolShell title="X"><Asker tone="danger" onAnswer={onAnswer} /></ToolShell>);
    const trigger = screen.getByRole('button', { name: 'Ask' });
    trigger.focus();
    fireEvent.click(trigger);
    const dialog = await screen.findByRole('alertdialog');
    expect(dialog).toHaveAttribute('aria-modal', 'true');
    expect(dialog).toHaveAttribute('data-tone', 'danger');
    expect(dialog).toHaveAccessibleName('Delete group "g"?');
    expect(screen.getByTestId('confirm-consequence')).toHaveTextContent('Removed at once.');
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Cancel' }));
    fireEvent.click(screen.getByRole('button', { name: 'Delete group' }));
    await waitFor(() => expect(onAnswer).toHaveBeenCalledWith(true));
    expect(screen.queryByRole('alertdialog')).toBeNull();
    // Focus goes back to what opened it.
    expect(document.activeElement).toBe(trigger);
  });

  it('the dialog is described by its body and its consequence', async () => {
    render(<ToolShell title="X"><Asker tone="danger" onAnswer={() => {}} /></ToolShell>);
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }));
    const dialog = await screen.findByRole('alertdialog');
    expect(dialog).toHaveAccessibleDescription('Body text Removed at once.');
  });

  it('without a body it is described by the consequence alone', async () => {
    function NoBody() {
      const confirm = useConfirm();
      return <button type="button" onClick={() => confirm({ title: 'T?', consequence: 'C.', confirmLabel: 'Go' })}>Ask</button>;
    }
    render(<ToolShell title="X"><NoBody /></ToolShell>);
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }));
    const dialog = await screen.findByRole('dialog');
    expect(dialog.getAttribute('aria-describedby')).toBe('da-confirm-consequence');
    expect(dialog).toHaveAccessibleDescription('C.');
  });

  it('default: focus on the confirm button', async () => {
    render(<ToolShell title="X"><Asker tone="default" onAnswer={() => {}} /></ToolShell>);
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }));
    const dialog = await screen.findByRole('dialog');
    expect(dialog).toHaveAttribute('data-tone', 'default');
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Delete group' }));
  });

  it('Esc cancels, and does not reach a document listener underneath (an open modal)', async () => {
    const onAnswer = vi.fn();
    const underneath = vi.fn();
    document.addEventListener('keydown', underneath);
    try {
      render(<ToolShell title="X"><Asker tone="danger" onAnswer={onAnswer} /></ToolShell>);
      fireEvent.click(screen.getByRole('button', { name: 'Ask' }));
      fireEvent.keyDown(await screen.findByRole('alertdialog'), { key: 'Escape' });
      await waitFor(() => expect(onAnswer).toHaveBeenCalledWith(false));
      expect(underneath).not.toHaveBeenCalled();
    } finally {
      document.removeEventListener('keydown', underneath);
    }
  });

  it('Tab stays inside the dialog', async () => {
    render(<ToolShell title="X"><Asker tone="danger" onAnswer={() => {}} /></ToolShell>);
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }));
    const dialog = await screen.findByRole('alertdialog');
    screen.getByRole('button', { name: 'Delete group' }).focus();
    fireEvent.keyDown(dialog, { key: 'Tab' });
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Cancel' }));
    fireEvent.keyDown(dialog, { key: 'Tab', shiftKey: true });
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Delete group' }));
  });

  it('outside a ToolShell the answer is no, never yes', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const onAnswer = vi.fn();
    render(<Asker tone="danger" onAnswer={onAnswer} />);
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }));
    await waitFor(() => expect(onAnswer).toHaveBeenCalledWith(false));
  });
});

function Deleter({ onUndo }: { onUndo: () => Promise<{ ok: boolean; message?: string }> }) {
  const showUndo = useUndoToast();
  return (
    <button type="button" onClick={() => showUndo({
      message: 'Group "g" deleted.', undoneMessage: 'Group "g" restored.',
      failedMessage: 'Group "g" could not be restored, so it stays deleted.', onUndo,
    })}>
      Delete
    </button>
  );
}

describe('undo toast via useUndoToast()', () => {
  it('offers Undo for 10 seconds, then goes', () => {
    vi.useFakeTimers();
    render(<ToolShell title="X"><Deleter onUndo={async () => ({ ok: true })} /></ToolShell>);
    // As a browser does on click: the trigger has focus (and keeps it).
    screen.getByRole('button', { name: 'Delete' }).focus();
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    expect(screen.getByTestId('undo-toast')).toHaveTextContent('Group "g" deleted.');
    act(() => { vi.advanceTimersByTime(9999); });
    expect(screen.getByRole('button', { name: 'Undo' })).toBeInTheDocument();
    act(() => { vi.advanceTimersByTime(1); });
    expect(screen.queryByTestId('undo-toast')).toBeNull();
  });

  it('Undo runs the reverse request and says it is undone', async () => {
    const onUndo = vi.fn(async () => ({ ok: true }));
    render(<ToolShell title="X"><Deleter onUndo={onUndo} /></ToolShell>);
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    await waitFor(() => expect(screen.getByTestId('undo-toast')).toHaveAttribute('data-phase', 'done'));
    expect(onUndo).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId('undo-toast')).toHaveTextContent('Group "g" restored.');
  });

  it.each([
    ['a refused request', async () => ({ ok: false, message: 'HTTP 403.' })],
    ['a thrown error', async () => { throw new Error('boom'); }],
  ])('a failed undo says so, as an alert that stays (%s)', async (_why, onUndo) => {
    render(<ToolShell title="X"><Deleter onUndo={onUndo as any} /></ToolShell>);
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveAttribute('data-phase', 'failed');
    expect(alert).toHaveTextContent('could not be restored, so it stays deleted');
    expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
    expect(screen.queryByTestId('undo-toast')).toBeNull();
  });
  it("an Undo that answers after a newer toast came up leaves that toast's offer alone", async () => {
    let finish: (v: { ok: boolean }) => void = () => {};
    const first = vi.fn(() => new Promise<{ ok: boolean }>((r) => { finish = r; }));
    const second = vi.fn(async () => ({ ok: true }));
    let which = first;
    render(<ToolShell title="X"><Deleter onUndo={() => which()} /></ToolShell>);
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    expect(screen.getByTestId('undo-toast')).toHaveAttribute('data-phase', 'running');
    which = second;
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    await act(async () => { finish({ ok: true }); });
    const toast = screen.getByTestId('undo-toast');
    expect(toast).toHaveAttribute('data-phase', 'offer');
    fireEvent.click(within(toast).getByRole('button', { name: 'Undo' }));
    await waitFor(() => expect(second).toHaveBeenCalledTimes(1));
  });
});

// A trigger that goes away with what it deleted (a row's own Delete button).
function SelfRemover() {
  const showUndo = useUndoToast();
  const [gone, setGone] = useState(false);
  return gone ? <p>row removed</p> : (
    <button type="button" onClick={() => { setGone(true); showUndo({ message: 'Row deleted.', onUndo: async () => ({ ok: true }) }); }}>
      Delete row
    </button>
  );
}

describe('undo toast: timing, focus and the live region', () => {
  it('pointer over the toast holds the countdown; leaving resumes it with the time that was left', () => {
    vi.useFakeTimers();
    render(<ToolShell title="X"><Deleter onUndo={async () => ({ ok: true })} /></ToolShell>);
    screen.getByRole('button', { name: 'Delete' }).focus();
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    act(() => { vi.advanceTimersByTime(4000); });
    fireEvent.mouseEnter(screen.getByTestId('undo-toast'));
    act(() => { vi.advanceTimersByTime(60000); });
    expect(screen.getByTestId('undo-toast')).toBeInTheDocument();
    fireEvent.mouseLeave(screen.getByTestId('undo-toast'));
    act(() => { vi.advanceTimersByTime(5999); });
    expect(screen.getByRole('button', { name: 'Undo' })).toBeInTheDocument();
    act(() => { vi.advanceTimersByTime(1); });
    expect(screen.queryByTestId('undo-toast')).toBeNull();
  });

  it('focus in the toast holds the countdown; focus leaving resumes it', () => {
    vi.useFakeTimers();
    render(<ToolShell title="X"><Deleter onUndo={async () => ({ ok: true })} /></ToolShell>);
    const trigger = screen.getByRole('button', { name: 'Delete' });
    fireEvent.click(trigger);
    act(() => { screen.getByRole('button', { name: 'Undo' }).focus(); });
    act(() => { vi.advanceTimersByTime(60000); });
    expect(screen.getByTestId('undo-toast')).toBeInTheDocument();
    act(() => { trigger.focus(); });
    act(() => { vi.advanceTimersByTime(10000); });
    expect(screen.queryByTestId('undo-toast')).toBeNull();
  });

  it('when the button that deleted is gone, focus goes to Undo instead of <body>', () => {
    render(<ToolShell title="X"><SelfRemover /></ToolShell>);
    const trigger = screen.getByRole('button', { name: 'Delete row' });
    trigger.focus();
    fireEvent.click(trigger);
    expect(screen.queryByRole('button', { name: 'Delete row' })).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Undo' }));
  });

  it('when the trigger is still there, focus stays on it', () => {
    render(<ToolShell title="X"><Deleter onUndo={async () => ({ ok: true })} /></ToolShell>);
    const trigger = screen.getByRole('button', { name: 'Delete' });
    trigger.focus();
    fireEvent.click(trigger);
    expect(document.activeElement).toBe(trigger);
  });

  it('closing the toast with focus inside moves focus to the tool name, not <body>', () => {
    render(<ToolShell title="Group Tool"><SelfRemover /></ToolShell>);
    fireEvent.click(screen.getByRole('button', { name: 'Delete row' }));
    const dismissBtn = screen.getByRole('button', { name: 'Dismiss' });
    act(() => { dismissBtn.focus(); });
    fireEvent.click(dismissBtn);
    expect(screen.queryByTestId('undo-toast')).toBeNull();
    const name = screen.getByText('Group Tool');
    expect(name).toHaveAttribute('tabindex', '-1');
    expect(document.activeElement).toBe(name);
  });

  it('keeps focus in the toast while undoing, then on Dismiss', async () => {
    render(<ToolShell title="X"><SelfRemover /></ToolShell>);
    fireEvent.click(screen.getByRole('button', { name: 'Delete row' }));
    const undoBtn = screen.getByRole('button', { name: 'Undo' });
    expect(document.activeElement).toBe(undoBtn);
    fireEvent.click(undoBtn);
    await waitFor(() => expect(screen.getByTestId('undo-toast')).toHaveAttribute('data-phase', 'done'));
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Dismiss' }));
  });

  it('the status region is in the page before any toast, and only its content changes', () => {
    render(<ToolShell title="X"><Deleter onUndo={async () => ({ ok: true })} /></ToolShell>);
    const region = screen.getByTestId('undo-live');
    expect(region).toHaveAttribute('role', 'status');
    expect(region).toHaveAttribute('aria-live', 'polite');
    expect(region).toBeEmptyDOMElement();
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    expect(screen.getByTestId('undo-live')).toBe(region);
    expect(region).toContainElement(screen.getByTestId('undo-toast'));
    fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
    expect(screen.getByTestId('undo-live')).toBe(region);
    expect(region).toBeEmptyDOMElement();
  });

  it('a failed undo is announced as an alert, outside the polite region', async () => {
    render(<ToolShell title="X"><Deleter onUndo={async () => ({ ok: false })} /></ToolShell>);
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    const alert = await screen.findByRole('alert');
    expect(screen.getByTestId('undo-live')).not.toContainElement(alert);
    expect(screen.getByTestId('undo-live')).toBeEmptyDOMElement();
  });
});
