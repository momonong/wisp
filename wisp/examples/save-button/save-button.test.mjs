import assert from 'node:assert/strict';
import test from 'node:test';
import { bindSave } from './save-button.mjs';

class Button extends EventTarget {
  disabled = false;
  click() {
    if (!this.disabled) this.dispatchEvent(new Event('click'));
  }
}

test('single save', async () => {
  const button = new Button();
  const messages = [];
  bindSave(button, async () => {}, message => messages.push(message));
  button.click();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(messages, ['已儲存']);
});

test('double click during save submits once', () => {
  const button = new Button();
  let calls = 0;
  bindSave(button, () => {
    calls += 1;
    return new Promise(() => {});
  }, () => {});
  button.click();
  button.click();
  assert.equal(calls, 1);
});
