/**
 * Every file the real portal build bundles: `node build.mjs --inputs`, which
 * builds in memory with the build's own esbuild options and prints the
 * metafile's inputs as absolute paths (#4292). A check whose scope is "what
 * ships" reads its scope from here rather than listing directories: esbuild
 * bundles whatever is imported, from any directory and with any JS suffix.
 *
 * Fail-closed: a build error throws (execFileSync), and so does a build that
 * reports no inputs, so a check can never pass by scanning nothing.
 */
import { execFileSync } from 'node:child_process';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

export const PORTAL = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');

/** The metafile inputs for *entryFiles*, or for the manifest's entries when none are given. */
export function bundleInputs(...entryFiles: string[]): string[] {
  const stdout = execFileSync(process.execPath, ['build.mjs', '--inputs', ...entryFiles], {
    // stderr piped: a build error lands in the thrown error, not the log.
    cwd: PORTAL, encoding: 'utf8', timeout: 120_000, stdio: ['ignore', 'pipe', 'pipe'],
  });
  const inputs: unknown = JSON.parse(stdout);
  if (!Array.isArray(inputs) || inputs.length === 0) {
    throw new Error('esbuild metafile has no inputs');
  }
  return inputs as string[];
}
