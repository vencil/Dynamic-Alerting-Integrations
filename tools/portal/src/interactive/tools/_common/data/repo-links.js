---
title: "_common — Repository link base"
purpose: |
  The one place the portal writes where its documents live. A tool links a
  document as `${REPO_BASE}/<path in the repo>`: the da-portal image serves no
  documentation site, so a relative link there falls back to the Hub.
  scripts/tools/lint/lint_html_doc_links.py checks that each path exists.
---

const REPO_BASE = 'https://github.com/vencil/Dynamic-Alerting-Integrations/blob/main';

export { REPO_BASE };
