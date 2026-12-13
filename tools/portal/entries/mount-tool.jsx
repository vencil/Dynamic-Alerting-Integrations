/**
 * Mounts one portal tool on the `#root` element of jsx-loader.html: inside
 * ToolShell (the page header, the capability banner, the confirmation dialog
 * and the undo toast every tool shares) and, within it, an ErrorBoundary, so
 * a tool that fails to render still has its way back to the Hub. build.mjs
 * generates one entry per tool in docs/assets/tool-registry.yaml, and every
 * entry is a call to mountTool with the tool's key, `shell:` and `title:`.
 * The registry's `shell:` picks a layout for the tool's body from SHELLS;
 * none means the tool lays out its own body.
 */
import { createRoot } from 'react-dom/client';
import { ErrorBoundary } from '../src/interactive/tools/_common/components/ErrorBoundary.jsx';
import { ToolShell } from '../src/interactive/tools/_common/shell/ToolShell.jsx';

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

/**
 * Render *Tool* on `#root`; *scope* names it in ErrorBoundary's report,
 * *title* ({en, zh}, the registry's) in the page header.
 */
export function mountTool(Tool, scope, shell, title) {
  const rootEl = document.getElementById('root');
  if (!rootEl) return;
  const tool = <Tool />;
  createRoot(rootEl).render(
    <ToolShell title={title}>
      <ErrorBoundary scope={scope}>{shell ? SHELLS[shell](tool) : tool}</ErrorBoundary>
    </ToolShell>,
  );
}
