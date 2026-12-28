---
title: "_common — DevVersionNote"
purpose: |
  Shown next to generated commands or files when they carry the source tree's
  placeholder version (ADR-504): a portal built from source, such as try-local,
  has no published image or chart to name. Renders nothing in a released portal.

  Props:
    text    string, everything the user is about to copy.
---

import React from 'react';
import { RELEASES_URL } from '../data/repo-links.js';

const t = window.__t || ((zh, en) => en);

// Keep the dots escaped: stamp_release.py rewrites the placeholder wherever it
// is spelled out, so a plain string here would become the release's own version
// and the note would show in every released portal.
const PLACEHOLDER = /(?<![0-9A-Za-z.])v?0\.0\.0-dev(?![0-9A-Za-z.-])/;

function DevVersionNote({ text }) {
  if (!PLACEHOLDER.test(text)) return null;
  return (
    <p role="note" data-testid="dev-version-note" className="my-3 p-3 rounded-lg text-sm bg-[color:var(--da-color-warning-soft)] text-[color:var(--da-color-warning-text)]">
      {t('這個入口網站是從原始碼建的，結尾是 -dev 的版號沒有發布，直接執行會失敗。請換成',
         'This portal was built from source: the version ending in -dev was never published, so running this as it is fails. Replace it with a ')}
      <a href={RELEASES_URL} target="_blank" rel="noopener noreferrer" className="underline">
        {t('已發布的版號', 'published version')}
      </a>{t('。', '.')}
    </p>
  );
}

export { DevVersionNote };
