import assert from 'node:assert/strict'
import test from 'node:test'

import { mediaTabSearchParams } from './mediaTabNavigation.mjs'

test('editor navigation writes an explicit deep-linkable tab', () => {
  const next = mediaTabSearchParams(new URLSearchParams('tab=overview&t=12.5'), 'editor')

  assert.equal(next.get('tab'), 'editor')
  assert.equal(next.get('t'), '12.5')
})

test('media tab navigation replaces only the selected tab', () => {
  const previous = new URLSearchParams('tab=editor&t=9')
  const next = mediaTabSearchParams(previous, 'activity')

  assert.equal(next.toString(), 'tab=activity&t=9')
  assert.equal(previous.toString(), 'tab=editor&t=9')
})
