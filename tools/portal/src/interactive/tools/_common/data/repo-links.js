---
title: "_common — Repository link base"
purpose: |
  The one place the portal writes where its documents live. A tool links a
  document as `${REPO_BASE}/<path in the repo>`: the da-portal image serves no
  documentation site, so a relative link there falls back to the Hub.
  scripts/tools/lint/lint_html_doc_links.py checks that each path exists.
  RELEASES_URL lists the published versions. DOCS_SITE is the public docs site
  (Chinese at its root, English under en/): a full URL for the same reason.
---

const REPO_BASE = 'https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main';

const RELEASES_URL = 'https://github.com/vencil/Dynamic-Alerting-Integrations/releases';

const DOCS_SITE = 'https://vencil.github.io/Dynamic-Alerting-Integrations/';

export { REPO_BASE, RELEASES_URL, DOCS_SITE };
