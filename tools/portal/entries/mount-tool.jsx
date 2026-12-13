/**
 * Mounts one portal tool on the `#root` element of jsx-loader.html, inside an
 * ErrorBoundary. build.mjs generates one entry per tool in
 * docs/assets/tool-registry.yaml, and every entry is a call to mountTool: the
 * registry's `shell:` picks a page layout from SHELLS, none means the tool
 * draws its own page.
 */
import { createRoot } from 'react-dom/client';
import { ErrorBoundary } from '../src/interactive/tools/_common/components/ErrorBoundary.jsx';

/**
 * Page layouts a registry entry can ask for with `shell:`.
 *
 * `centered`: a padded, token-themed page with the tool in a centred column,
 * for a tool that draws no page of its own because it also mounts inside
 * another tool (recipe-builder, inside tenant-manager's custom-alerts modal).
 */
export const SHELLS = {
  centered: (child) => (
    <div className="min-h-screen bg-gradient-to-br from-[color:var(--da-color-bg)] to-[color:var(--da-color-surface-hover)] p-8">
      <div className="max-w-2xl mx-auto">{child}</div>
    </div>
  ),
};

/** Render *Tool* on `#root`; *scope* names it in ErrorBoundary's report. */
export function mountTool(Tool, scope, shell) {
  const rootEl = document.getElementById('root');
  if (!rootEl) return;
  const tool = (
    <ErrorBoundary scope={scope}>
      <Tool />
    </ErrorBoundary>
  );
  createRoot(rootEl).render(shell ? SHELLS[shell](tool) : tool);
}
