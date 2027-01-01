/**
 * cli-playground's engine: the command line it builds is what the user pastes,
 * so a regression is a wrong command. The catalog itself is generated from
 * da-tools (scripts/tools/dx/_cli_catalog.py) and every line buildCommand can
 * produce from it is judged by check_cli_contract.py; here is the assembly.
 */
import { describe, it, expect, afterEach } from 'vitest';
import { COMMANDS, NETWORK_MODES } from '../src/interactive/tools/cli-playground/commands.js';
import {
  initCommandState,
  readHashCmd,
  setFlagValue,
  buildCommand,
} from '../src/interactive/tools/cli-playground/engine.js';

const DOCKER = 'docker run --rm --network=host --user "$(id -u):$(id -g)" ' +
  '-v "$(pwd):/workspace" -w /workspace ghcr.io/vencil/da-tools:v0.0.0-dev ';

// buildCommand for a made-up command `demo` with one field filled.
const demo = (field: any, value: any, kind = 'flags', isDocker = false) => buildCommand({
  isDocker,
  network: NETWORK_MODES.linux,
  selectedCommand: 'demo',
  command: { args: [], flags: [], [kind]: [field] },
  args: kind === 'args' ? { [field.name]: value } : {},
  flags: kind === 'flags' ? { [field.name]: value } : {},
});

describe('initCommandState', () => {
  it('seeds empty strings and unticked checkboxes', () => {
    const { args, flags } = initCommandState('check-alert');
    expect(args).toEqual({ alert_name: '', tenant: '' });
    expect(flags['--prometheus']).toBe('');
    expect(flags['--json']).toBe(false);
  });
});

describe('readHashCmd', () => {
  afterEach(() => {
    window.location.hash = '';
  });
  it('defaults to check-alert with no hash', () => {
    window.location.hash = '';
    expect(readHashCmd()).toBe('check-alert');
  });
  it('reads a valid ?cmd= from the URL hash', () => {
    window.location.hash = '#cmd=diagnose';
    expect(readHashCmd()).toBe('diagnose');
  });
  it('falls back to check-alert for an unknown cmd', () => {
    window.location.hash = '#cmd=__nope__';
    expect(readHashCmd()).toBe('check-alert');
    window.location.hash = '#cmd=constructor';
    expect(readHashCmd()).toBe('check-alert');
  });
});

describe('buildCommand', () => {
  const checkAlert = {
    isDocker: false,
    network: NETWORK_MODES.linux,
    selectedCommand: 'check-alert',
    command: COMMANDS['check-alert'],
    args: { alert_name: 'HighMemoryUsage', tenant: 'acme' },
    flags: {},
  };

  it('puts arguments first and leaves empty fields out', () => {
    expect(buildCommand(checkAlert)).toBe('da-tools check-alert HighMemoryUsage acme');
    expect(buildCommand({ ...checkAlert, args: { alert_name: 'OnlyThis', tenant: '' } }))
      .toBe('da-tools check-alert OnlyThis');
  });

  it('docker: mounts the current directory as you, and names the Prometheus the network reaches', () => {
    expect(buildCommand({ ...checkAlert, isDocker: true })).toBe(
      `${DOCKER}check-alert HighMemoryUsage acme --prometheus http://localhost:9090`);
    expect(buildCommand({ ...checkAlert, isDocker: true, network: NETWORK_MODES['docker-desktop'] })).toBe(
      `${DOCKER.replace('--network=host ', '')}check-alert HighMemoryUsage acme --prometheus http://host.docker.internal:9090`);
  });

  it('docker: the URL you typed wins over the preset', () => {
    expect(buildCommand({ ...checkAlert, isDocker: true, flags: { '--prometheus': 'http://prom:9090' } }))
      .toBe(`${DOCKER}check-alert HighMemoryUsage acme --prometheus http://prom:9090`);
  });

  it('docker: a command that queries no Prometheus unless told to is not given one', () => {
    // operator-check without --prometheus skips the Prometheus checks.
    expect(buildCommand({
      isDocker: true, network: NETWORK_MODES.linux, selectedCommand: 'operator-check',
      command: COMMANDS['operator-check'], ...initCommandState('operator-check'),
    })).not.toContain('--prometheus');
  });

  it('docker: a command that asks questions gets a terminal', () => {
    const scaffold = (nonInteractive: boolean) => buildCommand({
      isDocker: true, network: NETWORK_MODES.linux, selectedCommand: 'scaffold',
      command: COMMANDS.scaffold, args: {}, flags: { '--non-interactive': nonInteractive },
    });
    expect(scaffold(false)).toMatch(/^docker run --rm -it /);
    expect(scaffold(true)).not.toContain('-it ');
  });

  it('a checkbox adds the bare flag', () => {
    expect(demo({ name: '--verbose', type: 'checkbox' }, true)).toBe('da-tools demo --verbose');
    expect(demo({ name: '--verbose', type: 'checkbox' }, false)).toBe('da-tools demo');
  });

  it('several values: one flag with a list, or the flag repeated', () => {
    expect(demo({ name: '--rule-files', list: true }, ' a.yaml  b.yaml ')).toBe('da-tools demo --rule-files a.yaml b.yaml');
    expect(demo({ name: '--tenant', repeat: true }, 'db-a db-b')).toBe('da-tools demo --tenant db-a --tenant db-b');
    expect(demo({ name: 'metrics', list: true }, 'm1 m2', 'args')).toBe('da-tools demo m1 m2');
    // Quotes keep a value with a space together.
    expect(demo({ name: '--label', repeat: true }, `'site=New York' env="a b" x=1`))
      .toBe(`da-tools demo --label 'site=New York' --label 'env=a b' --label x=1`);
    expect(demo({ name: '--rule-files', list: true }, "'my rules/a.yaml' it's"))
      .toBe(`da-tools demo --rule-files 'my rules/a.yaml' 'it'\\''s'`);
  });

  it('quotes what the shell would read differently', () => {
    expect(demo({ name: '--exclude' }, '*.yaml')).toBe("da-tools demo --exclude '*.yaml'");
    expect(demo({ name: '--owner' }, 'team db')).toBe("da-tools demo --owner 'team db'");
    expect(demo({ name: '--owner' }, "it's; rm -rf $HOME")).toBe("da-tools demo --owner 'it'\\''s; rm -rf $HOME'");
    expect(demo({ name: 'path' }, '`id`', 'args')).toBe("da-tools demo '`id`'");
  });

  it('docker: migrate-credentials only prints the plan, the bare line can apply it', () => {
    const line = (isDocker: boolean) => buildCommand({
      isDocker, network: NETWORK_MODES.linux, selectedCommand: 'migrate-credentials',
      command: COMMANDS['migrate-credentials'], args: {},
      flags: { '--config-dir': 'conf.d', '--write': true, '--manifests-out': '/secrets' },
    });
    expect(line(true)).toBe(`${DOCKER}migrate-credentials --config-dir conf.d`);
    expect(line(false)).toBe('da-tools migrate-credentials --config-dir conf.d --write --manifests-out /secrets');
  });

  it('a command with subcommands of its own points at its help', () => {
    expect(COMMANDS['guard'].docsOnly).toBe(true);
    expect(buildCommand({
      isDocker: false, network: NETWORK_MODES.linux, selectedCommand: 'guard',
      command: COMMANDS['guard'], ...initCommandState('guard'),
    })).toBe('da-tools guard --help');
  });
});

describe('the network\'s Prometheus', () => {
  it('is not named beside the option that replaces --prometheus', () => {
    const line = (series: string) => buildCommand({
      isDocker: true,
      network: NETWORK_MODES.linux,
      selectedCommand: 'demo',
      command: { args: [], flags: [
        { name: '--series', oneOf: 1 }, { name: '--prometheus', env: 'PROMETHEUS_URL', oneOf: 1 },
      ] },
      args: {},
      flags: { '--series': series, '--prometheus': '' },
    });
    expect(line('series.json')).toBe(DOCKER + 'demo --series series.json');
    expect(line('')).toBe(`${DOCKER}demo --prometheus ${NETWORK_MODES.linux.prometheus}`);
  });
});

describe('setFlagValue', () => {
  const command = { args: [], flags: [
    { name: '--a', oneOf: 1 }, { name: '--b', oneOf: 1, type: 'checkbox' }, { name: '--c' },
  ] };
  it('of a one-of group, setting one clears the others', () => {
    expect(setFlagValue(command, { '--a': 'x', '--b': false, '--c': 'y' }, '--b', true))
      .toEqual({ '--a': '', '--b': true, '--c': 'y' });
    expect(setFlagValue(command, { '--a': 'x', '--b': false, '--c': 'y' }, '--c', 'z'))
      .toEqual({ '--a': 'x', '--b': false, '--c': 'z' });
  });
});
