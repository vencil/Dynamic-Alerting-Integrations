---
title: "_common — useDownload hook"
purpose: |
  Save generated text as a file. The one way a portal tool offers a
  download: a Blob object URL on a temporary <a download>, which works for
  any size (a `data:` URL carries the whole text in the href and some
  browsers cap its length) and keeps the bytes exactly as given.

  The anchor is attached to the document before the click (Firefox ignores a
  click on a detached anchor) and removed after it; the object URL is
  revoked on the next tick, once the browser has started the download.

  Closure deps: none.
  Returns:
    - download: (filename, text, mimeType = 'text/plain') => void
---

import { useCallback } from 'react';

function useDownload() {
  const download = useCallback((filename, text, mimeType = 'text/plain') => {
    const blob = new Blob([text], { type: `${mimeType};charset=utf-8` });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(() => URL.revokeObjectURL(url), 0);
  }, []);
  return { download };
}

export { useDownload };
