/**
 * _common/hooks/useDownload — the one way a portal tool saves generated text
 * as a file, and the tools that use it (playground, RBAC wizard, threshold
 * heatmap, release notes).
 *
 * jsdom has no URL.createObjectURL and does not navigate on an anchor click,
 * so both are stubbed: the stub keeps the Blob, the click spy records the
 * anchor's filename and whether it was in the document when clicked (Firefox
 * ignores a click on a detached anchor).
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import React from 'react';
import { render, screen, fireEvent, renderHook, act } from '@testing-library/react';
import { useDownload } from '../src/interactive/tools/_common/hooks/useDownload.js';
import TenantYAMLPlayground from '../src/interactive/tools/playground.jsx';
import ThresholdHeatmap from '../src/interactive/tools/threshold-heatmap.jsx';

type Saved = { filename: string; attached: boolean; blob: Blob };
let saved: Saved[];
let blobs: Map<string, Blob>;
let revoked: string[];

function readBlob(blob: Blob): Promise<string> {
  return new Promise((resolve) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result));
    r.readAsText(blob);
  });
}

beforeEach(() => {
  saved = [];
  blobs = new Map();
  revoked = [];
  let n = 0;
  (URL as any).createObjectURL = (b: Blob) => { const u = `blob:test/${n++}`; blobs.set(u, b); return u; };
  (URL as any).revokeObjectURL = (u: string) => { revoked.push(u); };
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    saved.push({ filename: this.download, attached: this.isConnected, blob: blobs.get(this.href)! });
  });
  vi.useFakeTimers({ toFake: ['setTimeout'] });
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  delete (URL as any).createObjectURL;
  delete (URL as any).revokeObjectURL;
});

describe('useDownload', () => {
  it('saves the exact text under the filename, from an anchor in the document, then cleans up', async () => {
    const { result } = renderHook(() => useDownload());
    const text = 'tenants:\n  db-a:\n    note: "閾值 ✓"\n';
    act(() => result.current.download('x.yaml', text, 'application/x-yaml'));

    expect(saved).toHaveLength(1);
    expect(saved[0].filename).toBe('x.yaml');
    expect(saved[0].attached).toBe(true);
    expect(saved[0].blob.type).toBe('application/x-yaml;charset=utf-8');
    expect(await readBlob(saved[0].blob)).toBe(text);
    expect(document.querySelectorAll('a[download]')).toHaveLength(0);

    expect(revoked).toEqual([]);
    act(() => { vi.runAllTimers(); });
    expect(revoked).toEqual(['blob:test/0']);
  });

  it('defaults to text/plain', () => {
    const { result } = renderHook(() => useDownload());
    act(() => result.current.download('a.txt', 'a'));
    expect(saved[0].blob.type).toBe('text/plain;charset=utf-8');
  });
});

describe('tools that download', () => {
  it('playground exports the editor text as tenant-config.yaml', async () => {
    render(<TenantYAMLPlayground />);
    const editor = screen.getAllByRole('textbox')[0] as HTMLTextAreaElement;
    fireEvent.click(screen.getByRole('button', { name: 'Export .yaml' }));
    expect(saved.map((s) => [s.filename, s.attached])).toEqual([['tenant-config.yaml', true]]);
    expect(await readBlob(saved[0].blob)).toBe(editor.value);
  });

  it('threshold heatmap downloads a CSV with a header row', async () => {
    render(<ThresholdHeatmap />);
    fireEvent.click(screen.getByRole('button', { name: 'Download CSV' }));
    expect(saved).toHaveLength(1);
    expect(saved[0].filename).toMatch(/^threshold-heatmap-\d{4}-\d{2}-\d{2}\.csv$/);
    expect(saved[0].attached).toBe(true);
    const csv = await readBlob(saved[0].blob);
    expect(csv.split('\n')[0]).toMatch(/^Tenant,/);
  });
});
