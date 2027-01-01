---
title: "da-tools CLI Playground - command-string engine"
purpose: |
  Pure helpers for cli-playground.jsx: initial field state for a command, the
  URL-hash -> command resolver, and the command-string builder. Kept free of
  other imports: check_cli_contract.py evaluates this file and commands.js on
  their own with node, and judges every command line buildCommand can produce.
---

import { COMMANDS } from './commands.js';

const IMAGE = 'ghcr.io/vencil/da-tools:v0.0.0-dev';

/* Flags the Docker line leaves out. migrate-credentials --write replaces the
 * credentials in the mounted conf.d with Secret references and writes their
 * only other copy to --manifests-out. That may not be in a git worktree, so not
 * in the one directory mounted here: it would go away with the container. */
const NOT_IN_DOCKER = { 'migrate-credentials': ['--write', '--manifests-out'] };

// The flags of a command that can be used where it runs.
function usableFlags(selectedCommand, command, isDocker) {
  const left = (isDocker && NOT_IN_DOCKER[selectedCommand]) || [];
  return command.flags.filter(f => !left.includes(f.name));
}

// Build initial state for a command's args/flags
function initCommandState(cmdKey) {
  const cmd = COMMANDS[cmdKey];
  const a = {};
  const f = {};
  cmd.args.forEach(arg => { a[arg.name] = ''; });
  cmd.flags.forEach(flag => { f[flag.name] = flag.type === 'checkbox' ? false : ''; });
  return { args: a, flags: f };
}

function readHashCmd() {
  try {
    const p = new URLSearchParams(window.location.hash.slice(1));
    const cmd = p.get('cmd');
    return (cmd && Object.hasOwn(COMMANDS, cmd)) ? cmd : 'check-alert';
  } catch(e) { return 'check-alert'; }
}

// One shell word: quoted only when the shell would read it differently.
function shellWord(value) {
  return /^[\w@%+=:,./-]+$/.test(value) ? value : `'${value.replace(/'/g, `'\\''`)}'`;
}

// The words of a field that takes several values, separated by spaces; quotes
// keep a value with spaces together, as in a shell ('site=New York').
function shellWords(value) {
  return (value.match(/(?:'[^']*'|"[^"]*"|\S)+/g) || [])
    .map(word => word.replace(/'([^']*)'|"([^"]*)"/g, (_, single, double) => single ?? double))
    .map(shellWord);
}

/* setFlagValue - the flags after `name` is set to `value`. Of a group the tool
 * accepts only one of (`oneOf`), setting one clears the others. */
function setFlagValue(command, flags, name, value) {
  const next = { ...flags, [name]: value };
  const group = command.flags.find(f => f.name === name)?.oneOf;
  if (group && value) {
    command.flags.forEach(f => {
      if (f.oneOf === group && f.name !== name) next[f.name] = f.type === 'checkbox' ? false : '';
    });
  }
  return next;
}

/* dockerPrefix - the `docker run` line up to the image, as in the CLI
 * reference: your user and the current directory, so files can be read and
 * written, and the network the user picked. `-it` for a command that asks
 * questions; without it the first one ends the run. */
function dockerPrefix(network, interactive) {
  return ['docker run --rm', interactive && '-it', network.network, '--user "$(id -u):$(id -g)"',
    '-v "$(pwd):/workspace" -w /workspace', IMAGE].filter(Boolean).join(' ');
}

/* buildCommand - assemble the copy-paste da-tools command string from the
 * current selection. A pure function taking the pieces of state it needs. */
function buildCommand({ isDocker, network, selectedCommand, command, args, flags }) {
  const ask = command.flags.some(f => f.name === '--non-interactive') && !flags['--non-interactive'];
  const parts = [isDocker ? dockerPrefix(network, ask) : 'da-tools', selectedCommand];

  // A command with subcommands of its own: its help is the place to go on.
  if (command.docsOnly) return [...parts, '--help'].join(' ');

  command.args.forEach(arg => {
    const value = args[arg.name];
    if (!value) return;
    parts.push(...(arg.list ? shellWords(value) : [shellWord(value)]));
  });

  usableFlags(selectedCommand, command, isDocker).forEach(flag => {
    let value = flags[flag.name];
    // In a container, localhost is the container: name the Prometheus the
    // chosen network reaches, unless the user did, or chose what replaces it.
    const replaced = flag.oneOf && command.flags.some(f => f.oneOf === flag.oneOf && flags[f.name]);
    if (!value && !replaced && isDocker && flag.env === 'PROMETHEUS_URL') value = network.prometheus;
    if (!value) return;
    if (flag.type === 'checkbox') parts.push(flag.name);
    else if (flag.list) parts.push(flag.name, ...shellWords(value));
    else if (flag.repeat) shellWords(value).forEach(v => parts.push(flag.name, v));
    else parts.push(flag.name, shellWord(value));
  });

  return parts.join(' ');
}

export { IMAGE, initCommandState, readHashCmd, setFlagValue, usableFlags, buildCommand };
