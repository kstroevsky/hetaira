/**
 * Live Headless Chromium Playwright E2E Suite for Hetaira Observatory (Slice 14).
 *
 * Runs against a live FastAPI + PostgreSQL 18 backend and the built production
 * `frontend/dist` bundle (served locally with `/api` proxied to FastAPI).
 *
 * Exercises ONLY synthetic Russian fixtures (zero private chat exports):
 *   1. Clean 6-entry Russian Pilot release surface + Group Portrait rendering
 *   2. P0.1 Russian archive search on live PG18 -> P0.2 Scoped Exact-Source Reader
 *      -> full page.reload() deep-link reproducibility -> browser Back restoration
 *   3. Evidence Basket -> P1.5 Investigation + Kitagawa Comparison Composer
 *      -> shared live cards on Обзор & Участники + pinned Исследования
 *   4. P0.2 Participant Identity Correction -> atomic cross-view pending_review
 *      -> pinned SavedInvestigation preserves historical quote -> Supersede with
 *      explicit opt-in dependency ack restores live card to current
 *   5. Отношения Pair Atlas (engagement vs alignment) + Идеи и споры
 *      ContinuingThread view
 *   6. Pilot <-> Legacy navigation toggle (persisted across reload, Legacy
 *      Back to `/` stays on Корпусы) + narrow viewport (640x900 <= 700px) usability
 *   7. Shared Snapshot Selector (S2 -> historical S1 -> reload -> S2) + Scope
 *      Breadcrumbs across views
 *   8. M1 Walkthrough: lens switch + cross-link + reload + Back + P0.4 Continuing
 *      Thread Composer live against PG18
 */

import assert from 'node:assert/strict'
import fs from 'node:fs'
import http from 'node:http'
import { createRequire } from 'node:module'
import path from 'node:path'

const require = createRequire(import.meta.url)

function loadPlaywright() {
  const candidates = [
    process.env.PLAYWRIGHT_MODULE,
    'playwright',
    'playwright-core',
    path.join(
      path.dirname(process.execPath),
      '..',
      'lib',
      'node_modules',
      '@playwright',
      'cli',
      'node_modules',
      'playwright',
    ),
  ].filter(Boolean)

  for (const modPath of candidates) {
    try {
      const loaded = require(modPath)
      if (loaded?.chromium?.launch) return loaded
    } catch {
      // Try next candidate
    }
  }
  throw new Error(
    `Playwright runtime not found. Set PLAYWRIGHT_MODULE or install playwright. Tried: ${candidates.join(', ')}`,
  )
}

const MIME_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.json': 'application/json; charset=utf-8',
  '.ico': 'image/x-icon',
  '.woff2': 'font/woff2',
}

function startStaticAndApiProxyServer(distDir, apiOrigin) {
  const target = new URL(apiOrigin)
  return new Promise((resolve, reject) => {
    const server = http.createServer((req, res) => {
      const reqUrl = req.url || '/'
      if (reqUrl.startsWith('/api/') || reqUrl === '/api' || reqUrl === '/health') {
        const proxyReq = http.request(
          {
            hostname: target.hostname,
            port: target.port,
            path: reqUrl,
            method: req.method,
            headers: {
              ...req.headers,
              host: target.host,
            },
          },
          (proxyRes) => {
            res.writeHead(proxyRes.statusCode || 502, proxyRes.headers)
            proxyRes.pipe(res)
          },
        )
        proxyReq.on('error', (err) => {
          if (!res.headersSent) {
            res.writeHead(502, { 'Content-Type': 'text/plain; charset=utf-8' })
            res.end(`API proxy error: ${err.message}`)
          } else {
            res.destroy(err)
          }
        })
        req.pipe(proxyReq)
        return
      }

      const urlPath = reqUrl.split('?')[0]
      const cleanRel = path.normalize(urlPath).replace(/^(\.\.(\/|\\|$))+/, '')
      let filePath = path.join(distDir, cleanRel === '/' ? 'index.html' : cleanRel)
      if (!fs.existsSync(filePath) || fs.statSync(filePath).isDirectory()) {
        filePath = path.join(distDir, 'index.html')
      }
      const ext = path.extname(filePath)
      res.writeHead(200, { 'Content-Type': MIME_TYPES[ext] || 'application/octet-stream' })
      fs.createReadStream(filePath).pipe(res)
    })
    server.on('error', reject)
    server.listen(0, '127.0.0.1', () => {
      const addr = server.address()
      resolve({
        server,
        baseUrl: `http://127.0.0.1:${addr.port}`,
      })
    })
  })
}

async function run() {
  const apiOrigin = process.env.HETAIRA_E2E_API_ORIGIN
  const distDir = process.env.HETAIRA_E2E_DIST_DIR
  assert.ok(apiOrigin, 'HETAIRA_E2E_API_ORIGIN must be set')
  assert.ok(distDir && fs.existsSync(path.join(distDir, 'index.html')), 'frontend/dist missing')

  const playwright = loadPlaywright()
  const { server, baseUrl } = await startStaticAndApiProxyServer(distDir, apiOrigin)
  let browser

  const consoleErrors = []
  const pageErrors = []
  const server5xx = []
  const unexpected4xx = []
  const expectedOptional404s = []

  try {
    browser = await playwright.chromium.launch({ headless: true })
    const context = await browser.newContext({ viewport: { width: 1366, height: 900 } })
    const page = await context.newPage()

    page.on('console', (msg) => {
      if (msg.type() === 'error') {
        const text = msg.text()
        // Chromium emits a generic network console.error for HTTP 404 responses;
        // verify every 404 URL explicitly via `response` handler below so real JS errors
        // AND unexpected 404s both fail the E2E suite strictly!
        if (!text.startsWith('Failed to load resource: the server responded with a status of 404')) {
          consoleErrors.push(text)
        }
      }
    })
    page.on('pageerror', (err) => {
      pageErrors.push(String(err))
    })
    page.on('response', (res) => {
      const status = res.status()
      const url = res.url()
      if (status >= 500) {
        server5xx.push(`${status} ${url}`)
      } else if (
        status === 404 &&
        // Both answer 404 until the analysis has been run; the views then offer to run it
        /^\/api\/corpora\/[^/]+\/(observatory|conversation-graph)$/.test(new URL(url).pathname)
      ) {
        expectedOptional404s.push(`${status} ${url}`)
      } else if (status >= 400) {
        unexpected4xx.push(`${status} ${url}`)
      }
    })

    // ------------------------------------------------------------------
    // Flow 1: 6-entry Russian Pilot Release Surface + Group Portrait
    // ------------------------------------------------------------------
    await page.goto(baseUrl, { waitUntil: 'networkidle' })
    for (const navLabel of [
      'Обзор',
      'Участники',
      'Отношения',
      'Идеи и споры',
      'Исследования',
      'Корпусы',
    ]) {
      await page.getByRole('button', { name: navLabel, exact: true }).waitFor({ state: 'visible' })
    }
    await page.getByText(/Портрет сообщества/i).waitFor({ state: 'visible' })
    await page.locator('.sk-hero').waitFor({ state: 'detached', timeout: 15_000 })
    // Verify unresolved sender accounting is visible on Group Portrait
    await page.getByText(/Без установленного автора/i).waitFor({ state: 'visible' })
    console.log('1..10')
    console.log('ok 1 - E2E_FLOW_1_OK: pilot_surface_and_group_portrait')

    // ------------------------------------------------------------------
    // Flow 2: P0.1 PG18 Archive Search -> P0.2 Exact Source Reader ->
    //         Reload Deep Link -> Browser Back Restoration
    // ------------------------------------------------------------------
    const searchInput = page.getByPlaceholder(/Поиск по всему снимку архива/i)
    await searchInput.fill('методология')
    await searchInput.press('Enter')

    // Wait for hits returned by live PG18 FTS/trigram
    const results = page.getByLabel('Результаты поиска по архиву')
    const firstHitBtn = results.getByRole('button', { name: 'Открыть источник' }).first()
    await firstHitBtn.waitFor({ state: 'visible' })
    await firstHitBtn.click()

    // P0.2 Scoped Source Context Reader opens with exact deep-link query params & highlight
    await page.getByLabel('Точный источник и контекст').waitFor({ state: 'visible' })
    await page.locator('.source-span-mark').first().waitFor({ state: 'visible' })
    await page.waitForFunction(() => {
      const params = new URLSearchParams(window.location.search)
      return params.has('snapshot') && params.has('message') && params.has('revision')
    })
    const deepLinkUrl = page.url()

    // Full browser reload MUST reproduce exact scoped source reader & highlight identically!
    await page.reload({ waitUntil: 'networkidle' })
    assert.equal(page.url(), deepLinkUrl)
    await page.getByLabel('Точный источник и контекст').waitFor({ state: 'visible' })
    await page.locator('.source-span-mark').first().waitFor({ state: 'visible' })

    // Pin anchor turn into the Evidence Basket directly from Scoped Source Context Reader
    await page
      .locator('.cs-anchor')
      .getByRole('button', { name: /В доказательства/i })
      .click()
    await page.getByRole('button', { name: /Корзина доказательств \(1\)/i }).waitFor({ state: 'visible' })

    // Navigate to Обзор then press browser Back -> MUST restore exact deep-link URL & Source Reader!
    await page.getByRole('button', { name: 'Обзор', exact: true }).click()
    await page.getByText(/Портрет сообщества/i).waitFor({ state: 'visible' })
    await page.locator('.sk-hero').waitFor({ state: 'detached', timeout: 15_000 })
    await page.goBack({ waitUntil: 'networkidle' })
    assert.equal(page.url(), deepLinkUrl, 'Back MUST restore exact scoped source deep-link URL')
    await page.getByLabel('Точный источник и контекст').waitFor({ state: 'visible' })
    await page.locator('.source-span-mark').first().waitFor({ state: 'visible' })
    console.log('ok 2 - E2E_FLOW_2_OK: pg18_search_source_reload_back')

    // ------------------------------------------------------------------
    // Flow 3: P1.5 Investigation + Kitagawa Comparison Composer
    // ------------------------------------------------------------------
    await page.getByRole('button', { name: /Корзина доказательств/i }).click()
    const modal = page.getByRole('dialog', { name: 'Собрать исследование' })
    await modal.waitFor({ state: 'visible' })

    await modal.getByLabel('Название исследования').fill('E2E Сдвиг откликов с разложением Китагавы')
    await modal.getByLabel('Исследовательский вопрос').fill('Меняется ли доля ответов внутри сопоставимых страт?')
    await modal.getByLabel('Раздел размещения').selectOption('participant')
    await modal.getByLabel('Вывод', { exact: true }).fill('Общий спад объясняется сдвигом состава страт, а не падением отклика.')
    await modal.getByLabel('Границы применимости').fill('Синтетический снимок PG18 E2E.')

    // Enable Kitagawa Comparison Builder inside InvestigationComposerModal
    await modal.getByLabel(/Прикрепить количественное сравнение/i).check()
    await modal.getByLabel('Что считаем').fill('вопросы')
    await modal.getByLabel('До, группа 1: название').fill('Прямые вопросы')
    await modal.getByLabel('До, группа 1: всего').fill('20')
    await modal.getByLabel('До, группа 1: подтверждено').fill('14')
    await modal.getByLabel('До, группа 1: неизвестно').fill('1')
    await modal.getByLabel('После, группа 1: название').fill('Прямые вопросы')
    await modal.getByLabel('После, группа 1: всего').fill('20')
    await modal.getByLabel('После, группа 1: подтверждено').fill('16')
    await modal.getByLabel('После, группа 1: неизвестно').fill('1')

    await modal.getByRole('button', { name: 'Опубликовать исследование' }).click()
    await modal.waitFor({ state: 'hidden' })

    // Redirects to Исследования (pinned SavedInvestigation) with Kitagawa block rendered!
    await page.getByLabel('Сохранённые исследования').waitFor({ state: 'visible' })
    await page.getByText('E2E Сдвиг откликов с разложением Китагавы').first().waitFor({ state: 'visible' })
    // 14 of 20 against 16 of 20 inside one stratum: all of the change is behaviour, none is composition
    await page.getByText(/70,0\s%\s→\s80,0\s%/).waitFor({ state: 'visible' })
    await page.getByText('Или просто сменился состав?').waitFor({ state: 'visible' })
    await page.getByText('Да, выросла', { exact: true }).waitFor({ state: 'visible' })
    await page.getByText(/^\+10,0\sп\.п\.$/).first().waitFor({ state: 'visible' })
    await page.getByText(/от \+5,0 до \+15,0\sп\.п\./).waitFor({ state: 'visible' })

    // Verify the SAME shared claim card is live on Обзор!
    await page.getByRole('button', { name: 'Обзор', exact: true }).click()
    await page.locator('summary', { hasText: 'Выводы группы' }).click()
    await page.getByText('Общий спад объясняется сдвигом состава страт, а не падением отклика.').waitFor({ state: 'visible' })
    console.log('ok 3 - E2E_FLOW_3_OK: comparison_composer_and_shared_live_cards')

    // ------------------------------------------------------------------
    // Flow 4: P0.2 Participant Identity Correction -> Atomic pending_review
    //         -> Opt-in Ack Supersede Recovery -> Pinned History Preserved
    // ------------------------------------------------------------------
    await page.getByRole('button', { name: 'Участники', exact: true }).click()
    await page.getByLabel('Двусторонний портрет участника').waitFor({ state: 'visible' })

    // Ensure the participant attached to the shared claim is selected (Анна is first alphabetically)
    await page.getByRole('button', { name: 'Уточнить имя' }).click()
    const idForm = page.getByLabel(/Коррекция имени участника/i)
    await idForm.waitFor({ state: 'visible' })
    await idForm.getByLabel('Новое отображаемое имя').fill('Анна Соколова')
    await idForm.getByLabel('Основание правки').fill('E2E проверка сопоставления имени')
    await idForm.getByRole('button', { name: 'Сохранить правку' }).click()

    await page.getByText(/Имя обновлено → «Анна Соколова»/i).waitFor({ state: 'visible' })

    // Check Обзор: shared claim MUST show "Требует пересмотра" atomically!
    await page.getByRole('button', { name: 'Обзор', exact: true }).click()
    await page.locator('summary', { hasText: 'Выводы группы' }).click()
    await page.getByText(/Требует пересмотра: изменилась зависимость/i).waitFor({ state: 'visible' })

    // Supersede with explicit opt-in acknowledgment (starts unchecked!)
    const claimCard = page.locator('.shared-claim-card').first()
    await claimCard.getByRole('button', { name: 'Новая версия' }).click()
    const ackBox = claimCard.getByLabel(/Зависимости проверены/)
    assert.equal(await ackBox.isChecked(), false, 'Opt-in ack box MUST start unchecked')
    await ackBox.check()
    await claimCard.getByLabel(/Обновлённый вывод/i).fill('Перепроверено после уточнения имени Анны Соколовой.')
    await claimCard.getByRole('button', { name: 'Принять новую версию' }).click()

    await page.getByText('Перепроверено после уточнения имени Анны Соколовой.').waitFor({ state: 'visible' })
    await page.waitForFunction(
      () => !document.body.textContent?.includes('Требует пересмотра: изменилась зависимость'),
    )

    // Verify pinned SavedInvestigation still reproduces historical v1 & flags live change!
    await page.getByRole('button', { name: 'Исследования', exact: true }).click()
    await page.getByText(/Живые выводы обновились после сохранения/i).waitFor({ state: 'visible' })
    await page.getByText('Общий спад объясняется сдвигом состава страт, а не падением отклика.').waitFor({ state: 'visible' })
    console.log('ok 4 - E2E_FLOW_4_OK: identity_correction_pending_review_and_ack_recovery')

    // ------------------------------------------------------------------
    // Flow 5: Отношения Pair Atlas + Идеи и споры (ContinuingThread)
    // ------------------------------------------------------------------
    await page.getByRole('button', { name: 'Отношения', exact: true }).click()
    await page.getByLabel(/Атлас отношений/i).waitFor({ state: 'visible' })
    await page
      .getByText(/Ответ не означает согласия|Прямых ответов друг другу/)
      .first()
      .waitFor({ state: 'visible' })

    await page.getByRole('button', { name: 'Идеи и споры', exact: true }).click()
    await page.getByLabel(/История идей, дискуссий и сквозных веток/i).waitFor({ state: 'visible' })
    await page.getByText('Спор о стандарте доказательств').first().waitFor({ state: 'visible' })
    console.log('ok 5 - E2E_FLOW_5_OK: relationships_atlas_and_idea_history')

    // ------------------------------------------------------------------
    // Flow 6: Pilot <-> Legacy Nav Toggle (persisted across reload) +
    //         Narrow Viewport (<= 700px) Usability
    // ------------------------------------------------------------------
    await page.getByRole('button', { name: /Классический режим/i }).click()
    assert.equal(
      await page.evaluate(() => window.localStorage.getItem('hetaira.navMode')),
      'legacy',
    )
    assert.equal(await page.getByRole('button', { name: 'Отношения', exact: true }).count(), 0)

    await page.goto(baseUrl, { waitUntil: 'networkidle' })
    assert.equal(
      await page.evaluate(() => window.localStorage.getItem('hetaira.navMode')),
      'legacy',
    )
    assert.equal(
      await page.getByRole('button', { name: 'Отношения', exact: true }).count(),
      0,
      'Pilot-only entries MUST stay hidden after reload in Legacy mode',
    )
    const legacyCorpusBtn = page.getByRole('button', { name: 'Корпусы', exact: true })
    await legacyCorpusBtn.waitFor({ state: 'visible' })
    assert.match(
      (await legacyCorpusBtn.getAttribute('class')) || '',
      /\bactive\b/,
      'Legacy reload landing MUST activate Корпусы',
    )

    // Navigate to Исследования in Legacy mode, then Back to '/' -> MUST remain on Корпусы!
    await page.getByRole('button', { name: 'Исследования', exact: true }).click()
    await page.getByLabel('Сохранённые исследования').waitFor({ state: 'visible' })
    await page.goBack({ waitUntil: 'networkidle' })
    assert.equal(
      await page.getByRole('button', { name: 'Отношения', exact: true }).count(),
      0,
      'Legacy Back to / MUST keep Pilot-only entries hidden',
    )
    assert.match(
      (await page.getByRole('button', { name: 'Корпусы', exact: true }).getAttribute('class')) || '',
      /\bactive\b/,
      'Legacy Back to / MUST land on Корпусы (not Pilot Обзор)',
    )

    // Switch back to Pilot mode
    await page.getByRole('button', { name: /Режим Hetaira \(пилот\)/i }).click()
    await page.getByRole('button', { name: 'Отношения', exact: true }).waitFor({ state: 'visible' })

    // Narrow viewport (640x900 <= 700px): Search & Filters MUST remain visible & usable!
    await page.setViewportSize({ width: 640, height: 900 })
    const narrowSearch = page.getByLabel('Поиск по архиву', { exact: true })
    await narrowSearch.waitFor({ state: 'visible' })
    await page.getByRole('button', { name: 'Фильтры', exact: true }).waitFor({ state: 'visible' })
    console.log('ok 6 - E2E_FLOW_6_OK: pilot_legacy_toggle_and_narrow_viewport')

    // Restore desktop viewport for Flows 7 & 8
    await page.setViewportSize({ width: 1366, height: 900 })

    // ------------------------------------------------------------------
    // Flow 7: Shared Snapshot Selector (S2 8 msgs -> Historical S1 6 msgs
    //         -> reload persistence -> reset back to S2)
    // ------------------------------------------------------------------
    await page.getByRole('button', { name: 'Обзор', exact: true }).click()
    await page.getByText(/^8 сообщений за/).waitFor({ state: 'visible' })
    const snapSelect = page.getByLabel('Снимок корпуса', { exact: true })
    await snapSelect.waitFor({ state: 'visible' })
    const snapOptions = await snapSelect.locator('option').evaluateAll((opts) =>
      opts.map((o) => ({ value: o.value, text: o.textContent || '' })),
    )
    assert.equal(snapOptions.length, 2, 'Expected exactly 2 snapshots (S2 latest, S1 historical)')
    const historicalSnap = snapOptions.find((o) => o.text.includes('Исторический'))
    assert.ok(historicalSnap, 'Expected historical snapshot S1 option')

    await snapSelect.selectOption(historicalSnap.value)
    await page.getByText('Исторический снимок').waitFor({ state: 'visible' })
    await page.getByText(/^6 сообщений за/).waitFor({ state: 'visible' })
    assert.equal(
      new URL(page.url()).searchParams.get('scope_snapshot'),
      historicalSnap.value,
      'URL MUST carry historical scope_snapshot',
    )

    // Full reload MUST preserve historical S1 scope!
    await page.reload({ waitUntil: 'networkidle' })
    await page.getByText('Исторический снимок').waitFor({ state: 'visible' })
    await page.getByText(/^6 сообщений за/).waitFor({ state: 'visible' })

    // Reset back to latest snapshot S2
    await page.getByRole('button', { name: 'К текущему снимку' }).click()
    await page.getByText(/^8 сообщений за/).waitFor({ state: 'visible' })
    assert.equal(new URL(page.url()).searchParams.get('scope_snapshot'), null)
    console.log('ok 7 - E2E_FLOW_7_OK: shared_snapshot_selector_and_historical_replay')

    // ------------------------------------------------------------------
    // Flow 8: M1 Cross-View Lens + Cross-Link + Reload + Back +
    //         P0.4 Continuing Thread Composer
    // ------------------------------------------------------------------
    // A pair without conclusions has no lens row, so the lens is chosen on Обзор and MUST carry over
    await page
      .getByRole('group', { name: 'Линзы портрета группы' })
      .getByRole('button', { name: 'Интеллектуальная' })
      .click()
    await page.getByRole('button', { name: 'Отношения', exact: true }).click()
    await page.getByLabel(/Атлас отношений/i).waitFor({ state: 'visible' })
    await page
      .getByRole('group', { name: 'Линзы пары' })
      .getByRole('button', { name: 'Интеллектуальная', pressed: true })
      .waitFor({ state: 'visible' })
    await page.getByText('Линза: Интеллектуальная').waitFor({ state: 'visible' })
    const relUrlWithLens = page.url()
    assert.equal(new URL(relUrlWithLens).searchParams.get('lens'), 'intellectual')

    // Follow cross-link to participant portrait -> origin return button appears & lens carries over!
    await page
      .getByRole('group', { name: 'Портреты участников пары' })
      .getByRole('button')
      .first()
      .click()
    await page.getByLabel('Двусторонний портрет участника').waitFor({ state: 'visible' })
    await page.getByRole('button', { name: /Вернуться: Отношения/i }).waitFor({ state: 'visible' })
    const destUrl = page.url()
    assert.equal(new URL(destUrl).searchParams.get('view'), 'people')
    assert.equal(new URL(destUrl).searchParams.get('lens'), 'intellectual')

    // Direct Browser Back (without reloading first) MUST clear origin return button and restore Отношения!
    await page.goBack({ waitUntil: 'networkidle' })
    assert.equal(page.url(), relUrlWithLens)
    await page.getByLabel(/Атлас отношений/i).waitFor({ state: 'visible' })
    assert.equal(
      await page.getByRole('button', { name: /Вернуться: Отношения/i }).count(),
      0,
      'Direct Back MUST clear stale origin return button',
    )

    // Re-enter cross-link, reload destination -> preserves lens & subject, then Back restores Отношения!
    await page
      .getByRole('group', { name: 'Портреты участников пары' })
      .getByRole('button')
      .first()
      .click()
    await page.getByLabel('Двусторонний портрет участника').waitFor({ state: 'visible' })
    await page.reload({ waitUntil: 'networkidle' })
    assert.equal(page.url(), destUrl)
    await page.getByText('Линза: Интеллектуальная').waitFor({ state: 'visible' })

    await page.goBack({ waitUntil: 'networkidle' })
    assert.equal(page.url(), relUrlWithLens)
    await page.getByLabel(/Атлас отношений/i).waitFor({ state: 'visible' })
    await page.getByText('Линза: Интеллектуальная').waitFor({ state: 'visible' })

    // Pin a search hit and create a brand-new P0.4 Continuing Thread via ThreadComposerModal!
    const sInput2 = page.getByPlaceholder(/Поиск по всему снимку архива/i)
    await sInput2.fill('методология')
    await sInput2.press('Enter')
    const pinBtn = page
      .getByLabel('Результаты поиска по архиву')
      .getByRole('button', { name: 'В доказательства' })
      .first()
    await pinBtn.waitFor({ state: 'visible' })
    await pinBtn.click()
    await page.getByRole('button', { name: 'Собрать ветку спора' }).click()
    const threadModal = page.getByRole('dialog', { name: 'Собрать ветку спора' })
    await threadModal.waitFor({ state: 'visible' })
    await threadModal.getByLabel('Название ветки').fill('E2E Ветка второго снимка')
    await threadModal.getByRole('button', { name: 'Создать ветку' }).click()
    await threadModal.waitFor({ state: 'hidden' })
    await page.getByLabel(/История идей, дискуссий и сквозных веток/i).waitFor({ state: 'visible' })
    await page.getByText('E2E Ветка второго снимка').first().waitFor({ state: 'visible' })
    console.log('ok 8 - E2E_FLOW_8_OK: m1_lens_crosslink_reload_back_and_thread_composer')

    // ------------------------------------------------------------------
    // Flow 9: CLOSE-04..07 Domain Operator Workbenches Live on PG18:
    //   OutcomeWorkbench (temporal_scope, state hash, manual DECISION) ->
    //   KnowledgeFlowWorkbench (EXPOSED, INCORPORATED_INTO_DECISION) ->
    //   Decision Reversal -> Live REVERSED binding disclosure ->
    //   SemanticIdentity (Confirm -> Reject -> CONTESTED -> SPLIT)!
    // ------------------------------------------------------------------
    const corporaResp = await fetch(`${apiOrigin}/api/corpora`)
    assert.equal(corporaResp.status, 200)
    const corporaList = await corporaResp.json()
    const domainCorpus = corporaList.find((c) => c.name === 'Доменный E2E Архив (PG18)')
    assert.ok(domainCorpus, 'Expected seeded Доменный E2E Архив (PG18)')

    await page.getByLabel('Корпус', { exact: true }).selectOption(domainCorpus.id)

    // Fetch exact proposition & concept coordinates from live PG18 semantic-identity & knowledge-flow APIs
    const siApiResp = await fetch(`${apiOrigin}/api/corpora/${domainCorpus.id}/semantic-identity`)
    assert.equal(siApiResp.status, 200)
    const siApiData = await siApiResp.json()
    const propMention = siApiData.chronological_mentions[0]
    assert.ok(propMention, 'Expected proposition mention on domain corpus')

    const kfApiResp = await fetch(`${apiOrigin}/api/corpora/${domainCorpus.id}/knowledge-flow`)
    assert.equal(kfApiResp.status, 200)
    const kfApiData = await kfApiResp.json()
    const reusedEvent = kfApiData.events.find((ev) => ev.event_type === 'REUSED')
    assert.ok(reusedEvent, 'Expected deterministic REUSED event on domain corpus')

    // 1) Open Исходы: verify temporal_scope & state hash, create manual DECISION via UI form
    // The methods list opens from its hub
    await page.getByRole('button', { name: 'Методы и проверка', exact: true }).click()
    await page.getByRole('button', { name: 'Исходы', exact: true }).click()
    const stateHash = () =>
      page
        .locator('dt')
        .filter({ hasText: /^Состояние$/ })
        .locator('xpath=following-sibling::dd[1]')
        .textContent()
    await page.getByText(/Расчёт сделан задним числом/).waitFor({ state: 'visible' })
    const outcomeHashBefore = await stateHash()
    assert.ok(outcomeHashBefore, 'Expected consumption_manifest state hash on OutcomeWorkbench')

    await page.getByText('Записать исход вручную', { exact: true }).click()
    await page.getByRole('combobox', { name: 'Что это', exact: true }).selectOption('DECISION')
    await page.getByLabel('Кто записывает', { exact: true }).fill('e2e-r1')
    await page.getByLabel('Идентификатор версии реплики', { exact: true }).fill(propMention.revision_id)
    await page.getByLabel('Начало фрагмента', { exact: true }).fill(String(propMention.start_codepoint))
    await page.getByLabel('Конец фрагмента', { exact: true }).fill(String(propMention.end_codepoint))
    await page.getByLabel('Идентификатор утверждения', { exact: true }).fill(propMention.id)
    await page.getByLabel('Обоснование', { exact: true }).fill('E2E manual decision on PG18')
    await page.getByRole('button', { name: 'Создать запись', exact: true }).click()

    const candidates = page.getByRole('region', { name: 'Кандидаты' })
    const findDecision = async () => {
      const decision = candidates.locator('.vw-picks button').filter({ hasText: 'Решение' }).first()
      const next = candidates.getByRole('button', { name: 'Дальше', exact: true })
      await candidates.locator('.vw-picks button').first().waitFor({ state: 'visible' })
      while (!(await decision.count()) && (await next.count()) && (await next.isEnabled())) {
        await next.click()
      }
      await decision.waitFor({ state: 'visible' })
      return decision
    }
    await page.getByText(/подтверждено [1-9]/).first().waitFor({ state: 'visible' })
    await findDecision()
    const outcomeHashAfter = await stateHash()
    assert.notEqual(
      outcomeHashAfter,
      outcomeHashBefore,
      'Outcome consumption_manifest state hash MUST change after manual DECISION creation',
    )

    // Lookup the newly created Decision ID from live API
    const outApiResp = await fetch(`${apiOrigin}/api/corpora/${domainCorpus.id}/outcomes`)
    assert.equal(outApiResp.status, 200)
    const outApiData = await outApiResp.json()
    const createdDecision = outApiData.objects.find((obj) => obj.object_type === 'DECISION')
    assert.ok(createdDecision, 'Expected newly created DECISION object in PG18 outcomes API')

    // 2) Open Потоки знаний: verify temporal_scope & state hash, submit EXPOSED + INCORPORATED_INTO_DECISION
    await page.getByRole('button', { name: 'Потоки знаний', exact: true }).click()
    await page.getByText(/Расчёт сделан задним числом/).waitFor({ state: 'visible' })
    assert.ok(await stateHash(), 'Expected consumption_manifest state hash on KnowledgeFlowWorkbench')

    // Manual EXPOSED event
    await page.getByText('Записать событие вручную', { exact: true }).click()
    await page.getByRole('combobox', { name: 'Вид упоминания', exact: true }).selectOption(reusedEvent.subject_scope)
    await page.getByLabel('Идентификатор упоминания', { exact: true }).fill(reusedEvent.subject_id)
    await page.getByLabel('Проверяющий', { exact: true }).fill('e2e-r1')
    await page.getByLabel('Участник', { exact: true }).fill(reusedEvent.actor_id)
    await page
      .getByLabel('Обоснование', { exact: true })
      .fill('E2E concept-specific exposure on PG18')
    await page.getByRole('button', { name: 'Сохранить событие', exact: true }).click()
    await page.locator('.kf-events').getByText('Увидел', { exact: true }).first().waitFor({
      state: 'attached',
    })

    // Switch to INCORPORATED_INTO_DECISION (verifying exposure auto-resets to UNKNOWN)
    await page.getByRole('combobox', { name: 'Событие', exact: true }).selectOption('INCORPORATED_INTO_DECISION')
    assert.equal(
      await page.getByRole('combobox', { name: 'Видел ли мысль раньше', exact: true }).inputValue(),
      'UNKNOWN',
      'Switching away from EXPOSED MUST auto-reset exposure_level to UNKNOWN',
    )
    await page.getByRole('combobox', { name: 'Вид упоминания', exact: true }).selectOption(reusedEvent.subject_scope)
    await page.getByLabel('Идентификатор упоминания', { exact: true }).fill(reusedEvent.subject_id)
    await page
      .getByLabel('Идентификатор версии реплики', { exact: true })
      .fill(reusedEvent.source_revision_id)
    await page
      .getByLabel('Начало фрагмента', { exact: true })
      .fill(String(reusedEvent.source_start_codepoint))
    await page
      .getByLabel('Конец фрагмента', { exact: true })
      .fill(String(reusedEvent.source_end_codepoint))
    await page.getByLabel('Идентификатор решения', { exact: true }).fill(createdDecision.id)
    await page.getByLabel('Когда', { exact: true }).fill('2026-01-02T12:00')
    await page.getByLabel('Обоснование', { exact: true }).fill('E2E decision incorporation on PG18')
    await page.getByRole('button', { name: 'Сохранить событие', exact: true }).click()
    const bindingRow = page.getByRole('row').filter({ hasText: createdDecision.id.slice(0, 8) })
    await bindingRow.filter({ hasText: /решено.*не отменено/ }).first().waitFor({ state: 'visible' })

    // 3) Reverse the Decision in Исходы via UI -> verify Потоки знаний discloses the reversal live!
    await page.getByRole('button', { name: 'Исходы', exact: true }).click()
    await (await findDecision()).click()
    await page.getByLabel('Проверяющий', { exact: true }).fill('e2e-r2')
    await page.getByRole('combobox', { name: 'Состояние', exact: true }).selectOption('reversed')
    await page.getByLabel('Когда это произошло', { exact: true }).fill('2026-01-03T12:00')
    await page.getByLabel('На что опираетесь', { exact: true }).fill('E2E explicit decision reversal')
    await page.getByRole('button', { name: 'Добавить запись', exact: true }).click()
    await page
      .getByRole('list', { name: 'История исхода' })
      .getByText('Отменено', { exact: true })
      .first()
      .waitFor({ state: 'visible' })

    await page.getByRole('button', { name: 'Потоки знаний', exact: true }).click()
    await bindingRow
      .filter({ hasText: /решено\s*отменено/ })
      .first()
      .waitFor({ state: 'visible' })

    // 4) SemanticIdentityWorkbench: Confirm (r1) -> Reject (r2) -> CONTESTED -> inline SPLIT
    await page.getByRole('button', { name: 'Идентичность', exact: true }).click()
    await page.getByText(/Проверка сделана задним числом/).waitFor({ state: 'visible' })
    const pairList = page.getByRole('region', { name: 'Пары на проверку' })
    await pairList.waitFor({ state: 'visible' })
    const nonExactCandidate = pairList
      .locator('.vw-picks button')
      .filter({ hasNotText: 'близость 1,000' })
      .first()
    if ((await nonExactCandidate.count()) > 0) {
      await nonExactCandidate.click()
    }
    await page.getByLabel('Проверяющий', { exact: true }).fill('e2e-r1')
    await page
      .getByRole('combobox', { name: 'Если связь есть, какая', exact: true })
      .selectOption('SEMANTICALLY_EQUIVALENT')
    await page.getByRole('button', { name: 'Подтвердить', exact: true }).click()
    await page.getByText(/^e2e-r1, .*связь подтверждена/).waitFor({ state: 'visible' })

    await page.getByLabel('Проверяющий', { exact: true }).fill('e2e-r2')
    await page.getByRole('button', { name: 'Отклонить', exact: true }).click()
    await page.getByRole('status').filter({ hasText: /Решения спорят/ }).waitFor({ state: 'visible' })

    const contestedCluster = page.getByRole('row').filter({ hasText: /оспорена, нужно разделить/ }).first()
    await contestedCluster.waitFor({ state: 'visible' })
    await contestedCluster.getByRole('button', { name: 'Разделить', exact: true }).click()
    await page.getByLabel('Почему', { exact: true }).fill('E2E live PG18 cluster split retraction')
    await page.getByRole('button', { name: 'Разделить группу', exact: true }).click()
    await page
      .getByRole('row')
      .filter({ hasText: /разделение/ })
      .filter({ hasText: /1 упоминание/ })
      .first()
      .waitFor({ state: 'visible' })

    console.log('ok 9 - E2E_FLOW_9_OK: domain_operator_split_decision_uptake_incorporation')

    // ------------------------------------------------------------------
    // Flow 10: CLOSE-01 CapabilitiesWorkbench & CLOSE-07 ReferenceReliabilityPanel
    // ------------------------------------------------------------------
    await page.getByRole('button', { name: 'Возможности', exact: true }).click()
    await page.getByRole('heading', { name: /Реализовано 40 из 40, научно подтверждено 0/ }).waitFor({ state: 'visible' })
    await page.getByText(/Пунктов плана закрыто: 39 из 39/).waitFor({ state: 'visible' })
    await page.getByText('0 из 40').first().waitFor({ state: 'visible' })
    await page.getByText(/связано с записями: 40 из 40/).waitFor({ state: 'visible' })

    await page.getByLabel('Транш').selectOption('F')
    await page.getByText('DOM-04-D1', { exact: true }).waitFor({ state: 'visible' })
    await page.getByRole('button', { name: 'Исторические (1)' }).click()
    await page.getByText('FIX-03-A', { exact: true }).waitFor({ state: 'visible' })
    await page.getByRole('button', { name: 'Отложенные (25)' }).click()
    await page.getByLabel('Найти', { exact: true }).fill('DEFER-LLM')
    await page.getByText('DEFER-LLM', { exact: true }).waitFor({ state: 'visible' })

    // Open Разметка (AnnotationWorkbench) with a live PG18 reference set and verify ReferenceReliabilityPanel
    const domainSnapsResp = await fetch(`${apiOrigin}/api/corpora/${domainCorpus.id}/snapshots`)
    assert.equal(domainSnapsResp.status, 200)
    const domainSnaps = await domainSnapsResp.json()
    assert.ok(domainSnaps.length > 0, 'Expected at least one snapshot on domainCorpus')
    const createRefSetResp = await fetch(`${apiOrigin}/api/annotation-sets`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        corpus_id: domainCorpus.id,
        snapshot_id: domainSnaps[0].id,
        name: 'e2e-pg18-ref-v1',
        target_size: 2,
      }),
    })
    assert.equal(
      createRefSetResp.status,
      201,
      `Expected live PG18 annotation-set creation to succeed, got ${await createRefSetResp.text()}`,
    )

    await page.getByRole('button', { name: 'Разметка', exact: true }).click()
    const protocols = page.getByRole('region', { name: 'Как набор защищён от самообмана' })
    await protocols.waitFor({ state: 'visible' })
    await page.locator('.an-desk').waitFor({ state: 'visible' })
    const deskLayoutBox = await page.locator('.an-desk').boundingBox()
    const panelBox = await protocols.boundingBox()
    assert.ok(
      deskLayoutBox && deskLayoutBox.height >= 200,
      `Expected annotation desk height >= 200px, got ${JSON.stringify(deskLayoutBox)}`,
    )
    assert.ok(
      panelBox && panelBox.y >= deskLayoutBox.y + deskLayoutBox.height - 1,
      `Expected the protocols below the desk without overlap: desk=${JSON.stringify(deskLayoutBox)}, panel=${JSON.stringify(panelBox)}`,
    )

    for (const [tab, button] of [
      [/^Отбор и проверка/, 'Заморозить контрольную выборку'],
      [/^Дрейф/, 'Заморозить протокол'],
      [/^Хронология/, 'Заморозить срез'],
      [/^Разбиение/, 'Зафиксировать правила набора'],
    ]) {
      await protocols.getByRole('tab', { name: tab }).click()
      await protocols.getByRole('button', { name: button, exact: true }).waitFor({ state: 'visible' })
    }

    console.log('ok 10 - E2E_FLOW_10_OK: capabilities_projection_and_reference_reliability_panel')

    assert.deepEqual(server5xx, [], `Unexpected HTTP 5xx responses: ${server5xx.join('; ')}`)
    assert.deepEqual(unexpected4xx, [], `Unexpected HTTP 4xx responses: ${unexpected4xx.join('; ')}`)
    assert.deepEqual(pageErrors, [], `Unexpected uncaught page errors: ${pageErrors.join('; ')}`)
    assert.deepEqual(consoleErrors, [], `Unexpected console errors: ${consoleErrors.join('; ')}`)

    console.log(
      `E2E_ALL_PASSED: 10/10 flows verified against live FastAPI + PG18 + Chromium (optional /observatory 404s: ${expectedOptional404s.length})`,
    )
  } finally {
    if (browser) await browser.close()
    await new Promise((resolve) => server.close(resolve))
  }
}

run().catch((err) => {
  console.error('E2E_FAILED:', err)
  process.exit(1)
})
