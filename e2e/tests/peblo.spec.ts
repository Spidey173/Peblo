import { test, expect } from '@playwright/test'

const API_URL = process.env.E2E_API_URL || 'http://localhost:8000'

test.describe('Peblo End-to-End Production Workflows', () => {
  test('full lifecycle: auth, note CRUD, outbox indexing, semantic RAG, OCC conflict, refresh rotation, and cleanup', async ({
    page,
    request,
  }) => {
    const unique = Date.now()
    const email = `e2e_${unique}@peblo.app`
    const username = `e2euser${unique}`
    const password = 'StrongPassword123!'

    // 1. User registration via UI
    await page.goto('/signup')
    await page.getByPlaceholder(/full name/i).fill('E2E Tester')
    await page.getByPlaceholder(/username/i).fill(username)
    await page.getByPlaceholder(/email/i).fill(email)
    await page.getByPlaceholder(/password/i).fill(password)
    await page.getByRole('button', { name: /create account|sign up/i }).click()
    await expect(page).toHaveURL(/\/(dashboard|notes)/)

    const accessToken = await page.evaluate(() => localStorage.getItem('peblo_token'))
    const refreshToken = await page.evaluate(() => localStorage.getItem('peblo_refresh_token'))
    expect(accessToken).toBeTruthy()
    expect(refreshToken).toBeTruthy()

    // 2. Create note via API/UI and verify initial version = 1
    const createResp = await request.post(`${API_URL}/api/notes`, {
      headers: { Authorization: `Bearer ${accessToken}` },
      data: {
        title: 'PostgreSQL Outbox Architecture',
        content: 'We use SELECT FOR UPDATE SKIP LOCKED with 120s worker leases for durable embedding indexing.',
      },
    })
    expect(createResp.status()).toBe(201)
    const note = await createResp.json()
    expect(note.version).toBe(1)

    // 3. Wait for background worker to complete indexing
    await expect
      .poll(
        async () => {
          const st = await request.get(`${API_URL}/api/notes/${note.id}/indexing-status`, {
            headers: { Authorization: `Bearer ${accessToken}` },
          })
          const job = await st.json()
          return job?.status
        },
        { timeout: 20_000, intervals: [500, 1000, 2000] }
      )
      .toBe('completed')

    // 4 & 5 & 6. Semantic retrieval + AI Q&A with source citations
    const ragResp = await request.post(`${API_URL}/api/ai/ask-vault`, {
      headers: { Authorization: `Bearer ${accessToken}` },
      data: { query: 'How do background workers claim durable indexing jobs safely?', top_k: 3 },
    })
    expect(ragResp.status()).toBe(200)
    const ragBody = await ragResp.json()
    expect(ragBody.sources.length).toBeGreaterThan(0)
    expect(ragBody.sources[0].note_id).toBe(note.id)

    // 7 & 8. Note editing & Concurrent Update OCC Conflict (HTTP 409)
    const v2Resp = await request.patch(`${API_URL}/api/notes/${note.id}`, {
      headers: { Authorization: `Bearer ${accessToken}` },
      data: { content: 'Updated content from Tab 1', version: 1 },
    })
    expect(v2Resp.status()).toBe(200)
    expect((await v2Resp.json()).version).toBe(2)

    const staleResp = await request.patch(`${API_URL}/api/notes/${note.id}`, {
      headers: { Authorization: `Bearer ${accessToken}` },
      data: { content: 'Conflicting stale edit from Tab 2', version: 1 },
    })
    expect(staleResp.status()).toBe(409)

    // 9. Refresh-token rotation and replay revocation
    const rotResp = await request.post(`${API_URL}/api/auth/refresh`, {
      data: { refresh_token: refreshToken },
    })
    expect(rotResp.status()).toBe(200)
    const rotated = await rotResp.json()
    expect(rotated.refresh_token).not.toBe(refreshToken)

    const replayResp = await request.post(`${API_URL}/api/auth/refresh`, {
      data: { refresh_token: refreshToken },
    })
    expect(replayResp.status()).toBe(401)

    // 10. Note deletion and vector cleanup
    const delResp = await request.delete(`${API_URL}/api/notes/${note.id}`, {
      headers: { Authorization: `Bearer ${rotated.access_token}` },
    })
    expect(delResp.status()).toBe(204)

    const vaultStatus = await request.get(`${API_URL}/api/ai/vault-status`, {
      headers: { Authorization: `Bearer ${rotated.access_token}` },
    })
    expect((await vaultStatus.json()).indexed_chunks).toBe(0)
  })
})
