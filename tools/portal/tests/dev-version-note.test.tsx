/**
 * The placeholder-version note: shown by the three tools that generate commands
 * in a portal built from source, gone once stamp_release.py has run.
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fireEvent, render, screen } from '@testing-library/react';
import { DevVersionNote } from '../src/interactive/tools/_common/components/DevVersionNote.jsx';
import CLIPlayground from '../src/interactive/tools/cli-playground.jsx';
import CICDSetupWizard from '../src/interactive/tools/cicd-setup-wizard.jsx';
import DeploymentWizard from '../src/interactive/tools/deployment-wizard.jsx';

const click = (name: RegExp) => fireEvent.click(screen.getAllByRole('button', { name })[0]);
const note = () => screen.queryByTestId('dev-version-note');

describe('DevVersionNote', () => {
  it.each([
    'docker run ghcr.io/vencil/da-tools:v0.0.0-dev --help',
    'helm install x oci://r/x --version 0.0.0-dev -n y',
    'tag: "v0.0.0-dev"',
  ])('shows for %s', (text) => {
    render(<DevVersionNote text={text} />);
    expect(note()).toHaveTextContent('published version');
  });

  it.each([
    'ghcr.io/vencil/da-tools:v2027.1.0',
    'registry.example/da-tools:v10.0.0-dev',
    'registry.example/da-tools:1.2-dev',
    'da-tools check-alert',
  ])('stays away for %s', (text) => {
    render(<DevVersionNote text={text} />);
    expect(note()).toBeNull();
  });

  it('never spells the placeholder out, which a release would rewrite', () => {
    const src = readFileSync(resolve(__dirname,
      '../src/interactive/tools/_common/components/DevVersionNote.jsx'), 'utf8');
    expect(src).not.toContain('0.0.0-dev');
  });

  it('is on the CLI playground for the Docker line only', () => {
    render(<CLIPlayground />);
    expect(note()).not.toBeNull();
    fireEvent.click(screen.getByRole('radio', { name: /Just the da-tools line/ }));
    expect(note()).toBeNull();
  });

  it('is on the CI/CD wizard while the image or the shown pipeline names the placeholder', () => {
    render(<CICDSetupWizard />);
    [0, 1, 2].forEach(() => click(/Next/));
    fireEvent.change(screen.getAllByRole('textbox')[0], { target: { value: 'db-a' } });
    click(/Add/);
    expect(note()).toBeNull();
    click(/Next/);
    expect(note()).not.toBeNull();
    fireEvent.change(screen.getByLabelText('da-tools image'), { target: { value: 'ghcr.io/vencil/da-tools:latest' } });
    expect(note()).toBeNull();
    click(/Show pipeline preview/);
    expect(note()).not.toBeNull();
  });

  it('is on the deployment wizard output', () => {
    render(<DeploymentWizard />);
    [0, 1, 2].forEach(() => click(/Next/));
    click(/MariaDB/);
    for (let i = 0; i < 5 && !screen.queryByRole('button', { name: /Generate Output/ }); i += 1) click(/Next/);
    expect(note()).toBeNull();
    click(/Generate Output/);
    expect(note()).not.toBeNull();
  });
});
