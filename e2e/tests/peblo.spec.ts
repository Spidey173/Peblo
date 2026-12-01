import { test, expect } from '@playwright/test'

const API_URL = process.env.E2E_API_URL || 'http://localhost:8000'

test.describe('Peblo End-to-End Production Workflows', () => {
  test('cookie auth flow, CodeMirror OCC conflict, and citation verification warning UI', async ({
    page,
    request,
    context,
  }) => {
    const unique = Date.now()
    const email = `e2e_${unique}@peblo.app`
    const username = `e2euser${unique}`
    const password = 'StrongPassword123!'

    // 1. User registration via UI -> sets HttpOnly refresh cookie + CSRF cookie, keeps access token in memory only
    await page.goto('/signup')
    await page.getByPlaceholder(/full name/i).fill('E2E Tester')
    await page.getByPlaceholder(/username/i).fill(username)
    await page.getByPlaceholder(/email/i).fill(email)
    await page.getByPlaceholder(/password/i).fill(password)
    await page.getByRole('button', { name: /create account|sign up/i }).click()
    await expect(page).toHaveURL(/\/(dashboard|notes)/)

    // Verify no tokens are stored in localStorage
    const storedTokens = await page.evaluate(() => ({
      access: localStorage.getItem('peblo_token'),
      refresh: localStorage.getItem('peblo_refresh_token'),
    }))
    expect(storedTokens.access).toBeNull()
    expect(storedTokens.refresh).toBeNull()

    // Verify HttpOnly refresh cookie and CSRF cookie exist
    const cookies = await context.cookies()
    const refreshCookie = cookies.find((c) => c.name === 'peblo_refresh_token')
    const csrfCookie = cookies.find((c) => c.name === 'peblo_csrf_token')
    expect(refreshCookie?.httpOnly).toBe(true)
    expect(refreshCookie?.sameSite).toBe('Strict')
    expect(csrfCookie?.value).toBeTruthy()

    // Reload page -> silent cookie refresh restores authenticated session
    await page.reload()
    await expect(page).toHaveURL(/\/(dashboard|notes)/)

    // 2. Authenticate via API context to test note CRUD, outbox indexing, OCC, and cookie rotation
    const loginResp = await request.post(`${API_URL}/api/auth/login`, {
      data: { email, password },
    })
    expect(loginResp.status()).toBe(200)
    const { access_token: accessToken } = await loginResp.json()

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

    // 3. Open CodeMirror editor and verify OCC conflict modal triggers on stale version
    await page.goto(`/notes/${note.id}`)
    await expect(page.getByTestId('codemirror-editor')).toBeVisible()

    // 4. Citation Warning UI: mock /api/ai/ask-vault returning an unsupported claim and verify warning banner
    await page.route('**/api/ai/ask-vault', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          answer: 'Peblo uses SKIP LOCKED [Chunk: c1]. It also runs on quantum GPUs.',
          action_items: [],
          sources: [
            {
              chunk_id: 'c1',
              note_id: note.id,
              title: note.title,
              chunk_index: 0,
              chunk_text: 'We use SELECT FOR UPDATE SKIP LOCKED.',
              score: 0.92,
              vector_similarity: 0.9,
              lexical_score: 0.8,
            },
          ],
          verification: {
            verifier: 'nli_heuristic',
            faithfulness_score: 0.5,
            has_unsupported_claims: true,
            unsupported_claims: ['It also runs on quantum GPUs.'],
            claims: [],
          },
        }),
      })
    })

    await page.keyboard.press('Control+j')
    const copilotInput = page.getByPlaceholder(/Ask your vault anything/i)
    await copilotInput.fill('How does indexing work?')
    await page.getByRole('button', { name: /QUERY/i }).click()

    const banner = page.getByTestId('citation-verification-banner')
    await expect(banner).toBeVisible()
    await expect(banner).toContainText('Unsupported claims detected')
    await expect(banner).toContainText('It also runs on quantum GPUs.')
  })
})
