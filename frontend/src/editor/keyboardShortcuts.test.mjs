import assert from 'node:assert/strict'
import test from 'node:test'

import {
  DEFAULT_EDITOR_SHORTCUTS,
  eventShortcut,
  isTextEntryTarget,
  normalizedShortcuts,
  remapShortcut,
  resolveShortcut,
} from './keyboardShortcuts.mjs'

function keyEvent(key, modifiers = {}) {
  return {
    key,
    code: '',
    ctrlKey: false,
    metaKey: false,
    altKey: false,
    shiftKey: false,
    ...modifiers,
  }
}

test('keyboard events normalize platform modifier and printable keys', () => {
  assert.equal(eventShortcut(keyEvent('s', { ctrlKey: true })), 'Mod+S')
  assert.equal(eventShortcut(keyEvent('s', { metaKey: true })), 'Mod+S')
  assert.equal(
    eventShortcut(keyEvent('{', {
      code: 'BracketLeft',
      altKey: true,
      shiftKey: true,
    })),
    'Alt+Shift+[',
  )
  assert.equal(eventShortcut(keyEvent('Shift', { shiftKey: true })), null)
})

test('shortcut resolution preserves defaults and accepts bounded overrides', () => {
  const shortcuts = normalizedShortcuts({
    blade: 'K',
    unknown: 'Q',
    save: 4,
  })
  assert.equal(shortcuts.blade, 'K')
  assert.equal(shortcuts.save, DEFAULT_EDITOR_SHORTCUTS.save)
  assert.equal(shortcuts.unknown, undefined)
  assert.equal(resolveShortcut(keyEvent('k'), shortcuts), 'blade')
})

test('remapping swaps a collision so every command remains reachable', () => {
  const shortcuts = remapShortcut(
    normalizedShortcuts(),
    'blade',
    DEFAULT_EDITOR_SHORTCUTS.mark_in,
  )
  assert.equal(shortcuts.blade, 'I')
  assert.equal(shortcuts.mark_in, 'B')
  assert.equal(new Set(Object.values(shortcuts)).size, Object.keys(shortcuts).length)
})

test('text-entry targets suppress unmodified editor commands', () => {
  assert.equal(isTextEntryTarget({ tagName: 'input' }), true)
  assert.equal(isTextEntryTarget({ tagName: 'DIV', isContentEditable: true }), true)
  assert.equal(isTextEntryTarget({ tagName: 'BUTTON' }), false)
})
