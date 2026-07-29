import assert from 'node:assert/strict'
import test from 'node:test'
import {
  DEFAULT_LOCALE,
  MESSAGES,
  detectLocale,
  normalizeLocale,
  translate,
} from './i18nCore.mjs'

test('locale normalization and negotiation are bounded to shipped languages', () => {
  assert.equal(normalizeLocale('es-MX'), 'es')
  assert.equal(normalizeLocale('EN_us'), 'en')
  assert.equal(normalizeLocale('fr'), DEFAULT_LOCALE)
  assert.equal(detectLocale(null, ['fr-FR', 'es-ES']), 'es')
  assert.equal(detectLocale('en', ['es-ES']), 'en')
})

test('initial Spanish catalog is complete and interpolation is deterministic', () => {
  assert.deepEqual(
    Object.keys(MESSAGES.es).sort(),
    Object.keys(MESSAGES.en).sort(),
  )
  assert.equal(
    translate('es', 'nav.notificationsCount', { count: 7 }),
    'Notificaciones · 7',
  )
  assert.equal(translate('es', 'missing.key'), 'missing.key')
  assert.equal(
    translate('en', 'auth.seededPassword', { email: 'owner@example.test' }),
    'The seeded password for owner@example.test must be changed before using the studio.',
  )
})
