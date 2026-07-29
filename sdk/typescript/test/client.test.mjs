import assert from 'node:assert/strict'
import test from 'node:test'
import { IdentityMediaStudioClient, StudioAPIError } from '../dist/index.js'

test('sends bearer authentication and stable idempotency keys', async () => {
  const requests = []
  const client = new IdentityMediaStudioClient({
    baseUrl: 'https://studio.example',
    token: 'studio_pat_typescript',
    fetch: async (input, init) => {
      requests.push({ input: String(input), init })
      return new Response(JSON.stringify({ id: 'project-1', name: 'Campaign' }), {
        status: 201,
        headers: { 'Content-Type': 'application/json' },
      })
    },
  })
  const project = await client.createProject('Campaign', {
    idempotencyKey: 'stable-typescript-key',
  })
  assert.equal(project.id, 'project-1')
  assert.equal(requests[0].input, 'https://studio.example/api/v1/projects')
  assert.equal(requests[0].init.headers.Authorization, 'Bearer studio_pat_typescript')
  assert.equal(requests[0].init.headers['Idempotency-Key'], 'stable-typescript-key')
})

test('throws a bounded token-safe API error', async () => {
  const client = new IdentityMediaStudioClient({
    baseUrl: 'https://studio.example',
    token: 'studio_pat_never_log',
    fetch: async () => new Response(
      JSON.stringify({ detail: 'API token requires scope automation:write' }),
      {
        status: 403,
        headers: {
          'Content-Type': 'application/json',
          'X-Request-Id': 'request-ts',
        },
      },
    ),
  })
  await assert.rejects(
    () => client.runWorkflowRecipe('recipe-1'),
    (error) => {
      assert.ok(error instanceof StudioAPIError)
      assert.equal(error.status, 403)
      assert.equal(error.requestId, 'request-ts')
      assert.match(error.message, /automation:write/)
      assert.doesNotMatch(error.message, /studio_pat_never_log/)
      return true
    },
  )
})

test('binds and resolves namespaced external identity IDs', async () => {
  const requests = []
  const client = new IdentityMediaStudioClient({
    baseUrl: 'https://studio.example',
    token: 'studio_pat_typescript',
    fetch: async (input, init) => {
      requests.push({ input: String(input), init })
      return new Response(JSON.stringify({ id: 'identity-1' }), {
        status: init.method === 'POST' ? 201 : 200,
        headers: { 'Content-Type': 'application/json' },
      })
    },
  })
  await client.addExternalIdentityId('identity-1', {
    system: 'archive',
    namespace: 'catalog',
    value: 'PERSON-9',
    idempotencyKey: 'external-id-person-9',
  })
  const resolved = await client.resolveExternalIdentityId(
    'archive',
    'PERSON-9',
    'catalog',
  )
  assert.equal(resolved.id, 'identity-1')
  assert.equal(
    requests[0].input,
    'https://studio.example/api/v1/identities/identity-1/external-ids',
  )
  assert.equal(requests[0].init.headers['Idempotency-Key'], 'external-id-person-9')
  assert.match(requests[1].input, /identity-external-ids\/resolve/)
  assert.match(requests[1].input, /namespace=catalog/)
})
