/**
 * The RBAC and Operator setup wizards ask before Reset clears what was
 * entered (useConfirm, tone danger): Cancel keeps it, Reset settings clears
 * it. Rendered inside ToolShell, as the page mounts them.
 */
import { describe, it, expect } from 'vitest';
import { screen, fireEvent, waitFor, within } from '@testing-library/react';
import RBACSetupWizard from '../src/interactive/tools/rbac-setup-wizard.jsx';
import { renderInShell, answerConfirm } from './helpers/in-shell';

// The group shows up as a card (its name may sit in an input's value).
const hasGroup = () => document.body.innerHTML.includes('team-one');

function addGroup(name: string) {
  const input = screen.getByPlaceholderText('Enter group name...');
  fireEvent.change(input, { target: { value: name } });
  fireEvent.keyDown(input, { key: 'Enter' });
}

describe('RBAC setup wizard — Reset asks first', () => {
  it('Cancel keeps the groups; Reset settings clears them', async () => {
    renderInShell(<RBACSetupWizard />);
    addGroup('team-one');
    expect(hasGroup()).toBe(true);

    fireEvent.click(screen.getByRole('button', { name: /Reset/ }));
    const dialog = await screen.findByRole('alertdialog');
    expect(within(dialog).getByTestId('confirm-consequence')).toHaveTextContent(/nothing has been applied to a cluster/);
    await answerConfirm('Cancel');
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
    expect(hasGroup()).toBe(true);

    fireEvent.click(screen.getByRole('button', { name: /Reset/ }));
    await answerConfirm('Reset settings');
    await waitFor(() => expect(hasGroup()).toBe(false));
  });
});
