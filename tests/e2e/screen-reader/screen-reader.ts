// NVDA (Windows) or VoiceOver (macOS), driven by Guidepup: presses keys
// through the real screen reader and keeps what it says.
import { spawn, type ChildProcess } from 'node:child_process';
import { appendFileSync, mkdirSync } from 'node:fs';
import {
  macOSActivateId, nvda, NVDAKeyCodeCommands, voiceOver, WindowsKeyCodes, WindowsModifiers,
} from '@guidepup/guidepup';
import { expect, type Page } from '../fixtures/portal-test';

const MAC = process.platform === 'darwin';
const reader = MAC ? voiceOver : nvda;
/** Where each flow's transcript goes; the workflow uploads it. */
const OUT = 'heard';
/** Quiet for this long means the screen reader has finished. */
const QUIET_MS = 4000;

const plain = (s: string) => s.replace(/\s+/g, ' ').trim().toLowerCase();

// Guidepup asks VoiceOver only for its LAST phrase, so one that is quickly
// followed by another is lost. This prints every phrase as it changes.
const POLL_VOICEOVER = `
set prev to ""
repeat
  try
    tell application "VoiceOver" to set p to content of last phrase
    if p is not prev then
      log p
      set prev to p
    end if
  end try
  delay 0.03
end repeat`;

export class ScreenReader {
  private phrases: string[] = [];
  private poller?: ChildProcess;

  constructor(private readonly page: Page, private readonly flow: string) {
    mkdirSync(OUT, { recursive: true });
  }

  async start(): Promise<void> {
    await reader.start({ capture: true });
    if (MAC) {
      this.poller = spawn('osascript', ['-e', POLL_VOICEOVER]);
      this.poller.stderr!.setEncoding('utf8')
        .on('data', (text: string) => this.phrases.push(...text.split('\n').filter(Boolean)));
      await this.page.bringToFront();
      await macOSActivateId('org.webkit.Playwright');
      await this.page.waitForTimeout(1000);
    } else {
      await this.page.bringToFront();
      await this.focusBrowserWindow();
    }
    // Into the page: without a click the keys stay with the browser.
    await this.page.locator('body').click({ position: { x: 2, y: 2 } });
    if (!MAC) await nvda.perform(NVDAKeyCodeCommands.exitFocusMode, { capture: false });
  }

  async stop(): Promise<void> {
    this.poller?.kill();
    await reader.stop();
  }

  /** NVDA reads the window title until it is the browser's. */
  private async focusBrowserWindow(): Promise<void> {
    const title = plain(await this.page.title());
    for (let i = 0; i < 10; i++) {
      await nvda.perform(NVDAKeyCodeCommands.reportTitle, { capture: 'initial' });
      if (plain(await nvda.lastSpokenPhrase()).startsWith(title)) return;
      await nvda.perform({ keyCode: [WindowsKeyCodes.Escape], modifiers: [WindowsModifiers.Alt] }, { capture: false });
      await this.page.waitForTimeout(500);
    }
    throw new Error('the browser window never came to the front');
  }

  /** Everything said from the start of `action` until it goes quiet. */
  async during(step: string, action: () => Promise<unknown>): Promise<string> {
    this.phrases = [];
    const { spokenPhrase } = await reader.capture(action, {
      capture: true, captureOptions: { initialTimeout: QUIET_MS },
    });
    return this.heard(step, spokenPhrase);
  }

  /** Presses a key the way a person does, through the screen reader. */
  async press(step: string, key: string): Promise<string> {
    this.phrases = [];
    await reader.press(key, { capture: true, captureOptions: { initialTimeout: QUIET_MS } });
    return this.heard(step, await reader.lastSpokenPhrase());
  }

  /** The screen reader's own "next heading" command. */
  async nextHeading(step: string): Promise<string> {
    this.phrases = [];
    await reader.nextHeading({ capture: true });
    return this.heard(step, await reader.lastSpokenPhrase());
  }

  private async heard(step: string, last: string): Promise<string> {
    if (MAC) await this.page.waitForTimeout(QUIET_MS);
    const said = [last, ...this.phrases].join(' | ');
    const line = JSON.stringify({ step, said });
    appendFileSync(`${OUT}/${MAC ? 'voiceover' : 'nvda'}-${this.flow}.jsonl`, `${line}\n`);
    console.log(line);
    return said;
  }
}

/**
 * Asserts one key phrase, never a whole announcement: role names, hints and
 * word order belong to the screen reader and change with its version. Soft,
 * so one run lists every phrase that is missing.
 */
export function expectSaid(said: string, phrase: string): void {
  expect.soft(plain(said)).toContain(plain(phrase));
}

export function expectNotSaid(said: string, phrase: string): void {
  expect.soft(plain(said)).not.toContain(plain(phrase));
}
