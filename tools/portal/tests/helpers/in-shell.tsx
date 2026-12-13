/**
 * Render a tool inside ToolShell, as entries/mount-tool.jsx mounts it: the
 * capability banner, useConfirm() and useUndoToast() need it. Also answers
 * an open confirmation dialog.
 */
import type { ReactElement } from 'react';
import { render, screen, within, fireEvent } from '@testing-library/react';
import { ToolShell } from '../../src/interactive/tools/_common/shell/ToolShell.jsx';

export function renderInShell(ui: ReactElement) {
  return render(<ToolShell title={{ en: 'Tool', zh: '工具' }}>{ui}</ToolShell>);
}

/** Click *label* in the open confirmation dialog (found by its test id). */
export async function answerConfirm(label: string) {
  const dialog = await screen.findByTestId('confirm-dialog');
  fireEvent.click(within(dialog).getByRole('button', { name: label }));
}
