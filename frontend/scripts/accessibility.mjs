import assert from 'node:assert/strict'
import { AxeBuilder } from '@axe-core/playwright'
import { chromium } from 'playwright'
import { createServer } from 'vite'

const user = Object.freeze({
  id: '00000000-0000-4000-8000-000000000001',
  email: 'accessibility@example.test',
  role: 'admin',
  is_active: true,
  must_change_password: false,
  last_login_at: '2026-07-24T12:00:00Z',
  created_at: '2026-07-24T12:00:00Z',
})

function json(route, body, status = 200) {
  return route.fulfill({
    status,
    contentType: 'application/json',
    body: JSON.stringify(body),
  })
}

async function mockApi(page, state) {
  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url())
    if (url.pathname.endsWith('/auth/me')) {
      if (state === 'anonymous') {
        return json(route, { detail: 'Not authenticated' }, 401)
      }
      return json(route, {
        ...user,
        must_change_password: state === 'password-change',
      })
    }
    if (url.pathname.endsWith('/health')) return json(route, { version: 'test' })
    if (/\/projects\/[^/]+$/.test(url.pathname)) {
      return json(route, {
        id: '00000000-0000-4000-8000-000000000010',
        name: 'Accessible project',
        description: '',
        created_at: '2026-07-24T12:00:00Z',
      })
    }
    if (/\/projects\/[^/]+\/pipeline$/.test(url.pathname)) {
      return json(route, {
        isolate_vocals: false,
        detect_overlaps: true,
        channel_mode: 'auto',
        transcribe: false,
        force_alignment: false,
        speaker_count: null,
        language: null,
      })
    }
    if (/\/projects\/[^/]+\/pronunciations$/.test(url.pathname)) {
      return json(route, {
        project_id: '00000000-0000-4000-8000-000000000010',
        revision: 0,
        fingerprint: '0'.repeat(64),
        entries: [],
      })
    }
    if (url.pathname.endsWith('/notifications')) {
      return json(route, { items: [], unread_count: 0 })
    }
    if (url.pathname.endsWith('/notifications/preferences')) {
      return json(route, {
        in_app_enabled: true,
        email_enabled: false,
        slack_enabled: false,
        teams_enabled: false,
        event_types: [
          'review_assignment',
          'review_mention',
          'review_comment',
          'review_status',
          'approval_assignment',
          'approval_decision',
          'due_reminder',
        ],
        email_mode: 'immediate',
        timezone: 'UTC',
        digest_hour: 9,
        mute_own_actions: true,
        email_transport: 'disabled',
        email_transport_configured: false,
        updated_at: null,
      })
    }
    if (url.pathname.endsWith('/notifications/status')) {
      return json(route, {
        email_transport: 'disabled',
        email_transport_configured: false,
        pending_email_count: 0,
        failed_email_count: 0,
        pending_channel_count: 0,
        failed_channel_count: 0,
      })
    }
    if (url.pathname.endsWith('/notifications/channels')) return json(route, [])
    if (url.pathname.endsWith('/voice-lab/status')) {
      return json(route, {
        openai_configured: false,
        rvc_runtime_installed: true,
        ready_rvc_profiles: state === 'voice-lab-audition' ? 1 : 0,
        tts_model: 'accessibility-test',
        tts_voices: [],
        tts_control_capabilities: {
          schema: 'studio.speech-controls.v1',
          provider: 'test',
          model: 'accessibility-test',
          controls: {},
          guidance: '',
        },
      })
    }
    if (url.pathname.endsWith('/voice-profiles')) {
      return json(route, state === 'voice-lab-audition' ? [{
        id: '00000000-0000-4000-8000-000000000070',
        name: 'Accessible audition voice',
        status: 'ready',
        engine_id: 'rvc-native',
      }] : [])
    }
    if (url.pathname.endsWith('/voice-lab/renders')) {
      return json(route, state === 'voice-lab-audition' ? [{
        id: '00000000-0000-4000-8000-000000000071',
        project_id: null,
        mode: 'upload',
        display_name: 'Accessible completed audition',
        voice_profile_id: '00000000-0000-4000-8000-000000000070',
        job_id: null,
        source_asset_id: '00000000-0000-4000-8000-000000000072',
        output_asset_id: '00000000-0000-4000-8000-000000000073',
        engine_id: 'rvc-native',
        params: { pitch_shift_semitones: 0 },
        status: 'succeeded',
        error: null,
        policy_decision_id: null,
        provenance: {},
        created_at: '2026-07-24T12:00:00Z',
        job: null,
      }] : [])
    }
    if (url.pathname.endsWith('/search/v2/semantic-index')) {
      return json(route, {
        project_id: '00000000-0000-4000-8000-000000000010',
        document_count: 1,
        fresh_document_count: 1,
        stale_document_count: 0,
        indexes: [{
          provider_id: '00000000-0000-4000-8000-000000000030',
          provider_key: 'accessible-semantic-provider',
          evaluation_run_id: '00000000-0000-4000-8000-000000000031',
          engine_id: 'accessible-semantic-engine',
          engine_version: '1.0',
          embedding_count: 1,
          indexed_at: '2026-07-24T12:00:00Z',
        }],
      })
    }
    if (url.pathname.endsWith('/search/v2')) {
      return json(route, {
        items: [{
          kind: 'project',
          entity_id: '00000000-0000-4000-8000-000000000010',
          project_id: '00000000-0000-4000-8000-000000000010',
          project_name: 'Accessible project',
          title: 'Accessible project',
          snippet: 'Keyboard and screen-reader test fixture',
          score: 1,
          feedback_token: 'accessibility-test-feedback-token',
        }],
        facets: {
          kind: { project: 1 },
          media_kind: {},
          status: {},
          modality: {},
          duration: {},
          model: {},
          confidence: {},
          identity_scope: {},
          rights: {},
          approval: {},
        },
        next_cursor: null,
        query_hash: '0'.repeat(64),
        interaction_id: '00000000-0000-4000-8000-000000000020',
        ranking: {
          requested: 'hybrid',
          applied: 'hybrid',
          minimum_semantic_similarity: 0.35,
          external_processing_allowed: false,
          semantic: {
            status: 'ready',
            provider_key: 'accessible-semantic-provider',
            engine_version: '1.0',
            hit_count: 1,
          },
        },
      })
    }
    if (url.pathname.endsWith('/identities') || url.pathname.endsWith('/identity-observations')) {
      return json(route, { items: [], next_cursor: null })
    }
    if (url.pathname.endsWith('/rights-portal')) {
      return json(route, {
        policies: [],
        identities: [],
        observations: [],
        references: [],
        approvals: [],
      })
    }
    if (url.pathname.endsWith('/workspace/overview')) {
      return json(route, {
        projects: [{
          id: '00000000-0000-4000-8000-000000000010',
          name: 'Accessible project',
          description: 'Keyboard and screen-reader test fixture',
          created_at: '2026-07-24T12:00:00Z',
          media_count: 1,
          ready_count: 1,
          total_duration_ms: 60_000,
          last_media_at: '2026-07-24T12:00:00Z',
          speaker_count: 1,
          unmatched_speakers: 0,
        }],
        attention: {
          failed_jobs: 0,
          running_jobs: 0,
          unmatched_speakers: 0,
          enrolling_profiles: [],
          global_speakers: 0,
          ready_profiles: 0,
        },
      })
    }
    if (url.pathname.endsWith('/events')) {
      return route.fulfill({
        status: 200,
        contentType: 'text/event-stream',
        body: 'event: close\ndata: {}\n\n',
      })
    }
    return json(route, [])
  })
}

async function scan(browser, baseUrl, scenario) {
  const context = await browser.newContext({
    colorScheme: scenario.theme,
    reducedMotion: 'reduce',
    viewport: scenario.viewport,
  })
  await context.addInitScript(({ locale, theme }) => {
    localStorage.setItem('studio.locale.v1', locale)
    localStorage.setItem('studio.theme.v1', theme)
  }, { locale: scenario.locale, theme: scenario.theme })
  const page = await context.newPage()
  const pageErrors = []
  page.on('pageerror', (error) => pageErrors.push(error.message))
  await mockApi(page, scenario.state)
  await page.goto(new URL(scenario.path ?? '/', baseUrl).href, { waitUntil: 'networkidle' })
  const results = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
    .analyze()
  await context.close()
  assert.deepEqual(pageErrors, [], `${scenario.name} raised browser errors`)
  assert.deepEqual(
    results.violations.map(({ id, impact, nodes }) => ({
      id,
      impact,
      targets: nodes.map((node) => node.target),
    })),
    [],
    `${scenario.name} has automated accessibility violations`,
  )
  return `${scenario.name}: ${results.passes.length} rules passed`
}

async function keyboardChecks(browser, baseUrl) {
  const context = await browser.newContext({
    colorScheme: 'dark',
    reducedMotion: 'reduce',
    viewport: { width: 1440, height: 900 },
  })
  await context.addInitScript(() => {
    localStorage.setItem('studio.locale.v1', 'en')
    localStorage.setItem('studio.theme.v1', 'dark')
  })
  const page = await context.newPage()
  await mockApi(page, 'authenticated')
  await page.goto(baseUrl, { waitUntil: 'networkidle' })

  await page.waitForFunction(() => document.activeElement?.id === 'main-content')
  await page.evaluate(() => {
    document.body.tabIndex = -1
    document.body.focus()
  })
  await page.keyboard.press('Tab')
  assert.equal(
    await page.evaluate(() => document.activeElement?.textContent),
    'Skip to main content',
    'skip link is the first keyboard stop',
  )
  await page.keyboard.press('Enter')
  assert.equal(
    await page.evaluate(() => document.activeElement?.id),
    'main-content',
    'skip link moves focus to main content',
  )

  const moreTools = page.getByRole('button', { name: 'More workspace tools', exact: true })
  await moreTools.focus()
  assert.equal(await moreTools.getAttribute('aria-expanded'), 'false')
  await page.keyboard.press('Enter')
  await page.waitForFunction(() => document.activeElement?.getAttribute('aria-expanded') === 'true')

  const searchLink = page.locator('nav[aria-label="Primary navigation"] a[href="/search"]').first()
  await searchLink.focus()
  await page.keyboard.press('Enter')
  await page.waitForURL('**/search')
  await page.waitForFunction(() => document.activeElement?.id === 'main-content')
  assert.match(await page.title(), /^Workspace discovery · Identity Media Studio$/)

  await page.goto(baseUrl, { waitUntil: 'networkidle' })
  const deleteButton = page.getByRole('button', { name: 'Delete project Accessible project' })
  await deleteButton.focus()
  await page.keyboard.press('Enter')
  const dialog = page.getByRole('alertdialog', { name: 'Delete project?' })
  await dialog.waitFor()
  assert.equal(await page.evaluate(() => document.activeElement?.textContent), 'Cancel')
  await page.keyboard.press('Tab')
  assert.equal(await page.evaluate(() => document.activeElement?.textContent), 'Delete project')
  await page.keyboard.press('Tab')
  assert.equal(await page.evaluate(() => document.activeElement?.textContent), 'Cancel')
  await page.keyboard.press('Escape')
  await dialog.waitFor({ state: 'detached' })
  assert.equal(
    await page.evaluate(() => document.activeElement?.getAttribute('aria-label')),
    'Delete project Accessible project',
    'dialog close restores trigger focus',
  )

  const locale = page.locator('select[aria-label="Language"]').first()
  await locale.selectOption('es')
  assert.equal(await page.locator('html').getAttribute('lang'), 'es')
  assert.equal(
    await page.locator('nav[aria-label="Navegación principal"]').count(),
    1,
    'locale changes update navigation semantics',
  )
  await context.close()
  return 'Keyboard shell, route focus, dialog trap/restore, and locale semantics passed'
}

async function voiceLabDeleteDialogChecks(browser, baseUrl) {
  const context = await browser.newContext({
    colorScheme: 'dark',
    reducedMotion: 'reduce',
    viewport: { width: 1440, height: 900 },
  })
  const page = await context.newPage()
  await mockApi(page, 'voice-lab-audition')
  await page.goto(new URL('/voice-lab', baseUrl).href, { waitUntil: 'networkidle' })
  const deleteButton = page.getByRole('button', {
    name: 'Delete audition Accessible completed audition',
  })
  await deleteButton.focus()
  await page.keyboard.press('Enter')
  const dialog = page.getByRole('alertdialog', { name: 'Delete this audition?' })
  await dialog.waitFor()
  assert.equal(await page.evaluate(() => document.activeElement?.textContent), 'Cancel')
  const results = await new AxeBuilder({ page })
    .include('[role="alertdialog"]')
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
    .analyze()
  assert.deepEqual(
    results.violations.map(({ id, impact, nodes }) => ({
      id,
      impact,
      targets: nodes.map((node) => node.target),
    })),
    [],
    'Voice Lab delete confirmation has automated accessibility violations',
  )
  await page.keyboard.press('Escape')
  await dialog.waitFor({ state: 'detached' })
  assert.equal(
    await page.evaluate(() => document.activeElement?.getAttribute('aria-label')),
    'Delete audition Accessible completed audition',
    'Voice Lab delete dialog restores trigger focus',
  )
  await context.close()
  return 'Voice Lab delete confirmation semantics, focus, escape, and axe checks passed'
}

const server = await createServer({
  logLevel: 'error',
  server: { host: '127.0.0.1', port: 0, strictPort: false },
})

let browser
try {
  await server.listen()
  const baseUrl = server.resolvedUrls?.local[0]
  assert.ok(baseUrl, 'Vite did not expose a local accessibility-test URL')
  browser = await chromium.launch({ headless: true })
  const scenarios = [
    {
      name: 'English dark sign-in',
      state: 'anonymous',
      locale: 'en',
      theme: 'dark',
      viewport: { width: 1280, height: 800 },
      path: '/',
    },
    {
      name: 'Spanish light sign-in',
      state: 'anonymous',
      locale: 'es',
      theme: 'light',
      viewport: { width: 390, height: 844 },
      path: '/',
    },
    {
      name: 'English dark required password change',
      state: 'password-change',
      locale: 'en',
      theme: 'dark',
      viewport: { width: 1280, height: 800 },
      path: '/',
    },
    {
      name: 'Spanish light authenticated shell',
      state: 'authenticated',
      locale: 'es',
      theme: 'light',
      viewport: { width: 390, height: 844 },
      path: '/',
    },
    {
      name: 'English dark authenticated shell',
      state: 'authenticated',
      locale: 'en',
      theme: 'dark',
      viewport: { width: 1440, height: 900 },
      path: '/',
    },
    ...[
      ['/search?q=project', 'Search'],
      ['/identities', 'Identity registry'],
      ['/governance', 'Rights and approvals'],
      ['/reviews', 'Review inbox'],
      ['/notifications', 'Notifications'],
      ['/my-rights', 'Rights holder portal'],
      ['/voices', 'Voice library'],
      ['/voice-lab', 'Voice Lab'],
      ['/realtime', 'Realtime lab'],
      ['/sessions', 'Sessions'],
      ['/models', 'Models and routing'],
      ['/settings', 'System settings'],
      ['/users', 'Users'],
      ['/developer', 'Developer and API'],
      ['/projects/00000000-0000-4000-8000-000000000010', 'Project library'],
      ['/projects/00000000-0000-4000-8000-000000000010/pipeline', 'Project pipeline'],
      ['/projects/00000000-0000-4000-8000-000000000010/editor', 'Project editor index'],
      ['/projects/00000000-0000-4000-8000-000000000010/replacements', 'Project face replacement'],
      ['/projects/00000000-0000-4000-8000-000000000010/reviews', 'Project reviews'],
      ['/projects/00000000-0000-4000-8000-000000000010/automation', 'Project automation'],
      ['/projects/00000000-0000-4000-8000-000000000010/search?q=project', 'Project search'],
      ['/projects/00000000-0000-4000-8000-000000000010/speakers', 'Project speakers'],
      ['/projects/00000000-0000-4000-8000-000000000010/voices', 'Project voices'],
      ['/projects/00000000-0000-4000-8000-000000000010/batch-renders', 'Project batch renders'],
      ['/projects/00000000-0000-4000-8000-000000000010/capture', 'Project live capture'],
      ['/projects/00000000-0000-4000-8000-000000000010/realtime', 'Project realtime'],
      ['/projects/00000000-0000-4000-8000-000000000010/settings', 'Project settings'],
    ].map(([path, label]) => ({
      name: `English dark ${label}`,
      state: 'authenticated',
      locale: 'en',
      theme: 'dark',
      viewport: { width: 1440, height: 900 },
      path,
    })),
  ]
  for (const scenario of scenarios) {
    console.log(await scan(browser, baseUrl, scenario))
  }
  console.log(await keyboardChecks(browser, baseUrl))
  console.log(await voiceLabDeleteDialogChecks(browser, baseUrl))
} finally {
  await browser?.close()
  await server.close()
}
