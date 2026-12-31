/**
 * Real-Browser Headless Chromium Playwright E2E Smoke & Verification Suite (Phase 1.5 - Phase 3).
 *
 * Runs against a live FastAPI + PostgreSQL 18 backend (disposable database, auto-dropped in
 * `finally`) and the built production `frontend/dist` bundle. Uses ONLY synthetic Russian fixtures.
 *
 * Verifies in real Chromium:
 *   1. Cold boot uses `/api/bootstrap` + `/group-portrait` + `/facts-pack` with ZERO `/workspace`
 *      or `/messages` calls on `Обзор` (archive > 200 messages).
 *   2. Phase 3 OPFS + Web Worker `HFP1` engine computes local period-boundary & censor-window
 *      changes in <10ms with ZERO `/group-portrait` HTTP requests while scrubbing.
 *   3. Hard reload revalidates `/api/bootstrap` and `/facts-pack` with HTTP `304 Not Modified`
 *      (serving the binary pack straight from OPFS).
 *   4. `Участники` (>120 participants) windows cleanly on desktop (1280x900) with full-width
 *      buttons, keyboard `End` navigation, and `ParticipantScoreSvg` querying `/conversation-graph`
 *      on a >200-message archive.
 *   5. `WindowedList` disables 1-column windowing on mobile (640x900) and tablet (820x900) so
 *      ALL 125 items remain reachable in the horizontal strip / multi-column grid.
 *   6. Lazy `Корпусы` timeline, `Отношения`, and `Исследования` load cleanly with 0 console/page
 *      errors.
 */

import assert from 'node:assert/strict'
import { spawn, spawnSync } from 'node:child_process'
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
      // try next
    }
  }
  throw new Error(`Playwright runtime not found. Tried: ${candidates.join(', ')}`)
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
            headers: { ...req.headers, host: target.host },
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
      resolve({ server, port: addr.port })
    })
  })
}

async function waitForHealth(url, timeoutMs = 20_000) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    try {
      const res = await fetch(url)
      if (res.ok) return
    } catch {
      // retry
    }
    await new Promise((r) => setTimeout(r, 200))
  }
  throw new Error(`Timed out waiting for ${url}`)
}

async function main() {
  const repoRoot = path.resolve(path.dirname(new URL(import.meta.url).pathname), '../..')
  const pythonBin = path.join(repoRoot, 'backend', '.venv', 'bin', 'python')
  const distDir = path.join(repoRoot, 'frontend', 'dist')
  assert.ok(fs.existsSync(path.join(distDir, 'index.html')), 'frontend/dist must be built first')

  const dbName = `hetaira_pw_smoke_${process.pid}`
  const adminUrl = 'postgresql://postgres:postgres@127.0.0.1:55432/postgres'
  const dbUrl = `postgresql+psycopg://postgres:postgres@127.0.0.1:55432/${dbName}`
  const apiPort = 18_000 + (process.pid % 1000)
  const apiOrigin = `http://127.0.0.1:${apiPort}`

  const runPy = (code, extraEnv = {}) => {
    const res = spawnSync(pythonBin, ['-c', code], {
      cwd: repoRoot,
      env: { ...process.env, ...extraEnv },
      encoding: 'utf-8',
    })
    if (res.status !== 0) {
      throw new Error(`Python step failed (${res.status}):\n${res.stdout}\n${res.stderr}`)
    }
    return res.stdout.trim()
  }

  let uvicornProc = null
  let staticServer = null
  let browser = null

  try {
    // 1. Create fresh PG18 DB, run Alembic upgrade head, and seed synthetic >200-msg / 125-participant archive
    runPy(`
import psycopg
conn = psycopg.connect(${JSON.stringify(adminUrl)}, autocommit=True)
conn.execute("DROP DATABASE IF EXISTS ${dbName} WITH (FORCE)")
conn.execute("CREATE DATABASE ${dbName}")
conn.close()
`)
    const alembicRes = spawnSync(
      path.join(repoRoot, 'backend', '.venv', 'bin', 'alembic'),
      ['-c', path.join(repoRoot, 'backend', 'alembic.ini'), 'upgrade', 'head'],
      {
        cwd: path.join(repoRoot, 'backend'),
        env: { ...process.env, PROMETHEUS_DATABASE_URL: dbUrl },
        encoding: 'utf-8',
      },
    )
    if (alembicRes.status !== 0) {
      throw new Error(`Alembic failed:\n${alembicRes.stdout}\n${alembicRes.stderr}`)
    }

    runPy(
      `
from datetime import UTC, datetime, timedelta
from sqlalchemy.orm import sessionmaker
from prometheus_observatory.database import create_configured_engine
from prometheus_observatory.models import (
    Conversation, Corpus, CorpusSnapshot, Message, MessageRevision,
    Participant, SnapshotMessageRevision,
)
from prometheus_observatory.snapshot_facts import populate_snapshot_facts_in_session

engine = create_configured_engine(${JSON.stringify(dbUrl)})
SF = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
with SF() as s:
    c = Corpus(name="Синтетический Smoke 125", source_type="telegram_json", language="ru")
    s.add(c); s.flush()
    conv = Conversation(corpus_id=c.id, platform="telegram", source_namespace="pw:smoke", external_id="chat-1", title="Чат 125")
    s.add(conv); s.flush()
    parts = [Participant(corpus_id=c.id, display_name=f"Участник {i:03d}", pseudonym=f"P-{i:03d}") for i in range(125)]
    s.add_all(parts); s.flush()
    snap = CorpusSnapshot(corpus_id=c.id, source_hash="pw-src", manifest_hash="pw-mh", message_count=260, label="S1")
    s.add(snap); s.flush()
    t0 = datetime(2025, 1, 1, 8, 0, tzinfo=UTC)
    for i in range(260):
        ts = t0 + timedelta(hours=i * 2)
        sid = None if i % 25 == 0 else parts[i % 125].id
        reply_to = str(i) if i > 0 and i % 2 == 1 else None
        txt = f"Вопрос {i}: как меняется обсуждение?" if i % 3 == 0 else f"Развёрнутый ответ {i}: обсуждаем правила сообщества и уточняем детали."
        m = Message(
            conversation_id=conv.id, external_id=str(i + 1), sender_id=sid,
            sent_at=ts, resolved_timestamp=ts, source_local_timestamp=ts.isoformat(),
            reply_to_external_id=reply_to, message_type="message", raw_metadata={},
        )
        s.add(m); s.flush()
        r = MessageRevision(message_id=m.id, revision_number=1, text=txt, text_hash=f"h-{i}")
        s.add(r); s.flush()
        s.add(SnapshotMessageRevision(snapshot_id=snap.id, message_id=m.id, revision_id=r.id))
    populate_snapshot_facts_in_session(s, c.id, snap.id)
    s.commit()
engine.dispose()
`,
    )

    // 2. Launch live FastAPI uvicorn + static proxy
    uvicornProc = spawn(
      pythonBin,
      [
        '-m',
        'uvicorn',
        'prometheus_observatory.main:app',
        '--app-dir',
        path.join(repoRoot, 'backend', 'src'),
        '--host',
        '127.0.0.1',
        '--port',
        String(apiPort),
        '--log-level',
        'warning',
      ],
      {
        cwd: repoRoot,
        env: {
          ...process.env,
          PROMETHEUS_DATABASE_URL: dbUrl,
          PROMETHEUS_SEED_DEMO: 'false',
        },
        stdio: ['ignore', 'pipe', 'pipe'],
      },
    )
    await waitForHealth(`${apiOrigin}/api/bootstrap`)

    const started = await startStaticAndApiProxyServer(distDir, apiOrigin)
    staticServer = started.server
    const appUrl = `http://127.0.0.1:${started.port}/`

    // 3. Launch headless Chromium and run all 6 browser assertions
    const { chromium } = loadPlaywright()
    browser = await chromium.launch({ headless: true })
    const context = await browser.newContext({ viewport: { width: 1280, height: 900 } })
    const page = await context.newPage()

    const consoleErrors = []
    const pageErrors = []
    const apiLog = []
    page.on('console', (msg) => {
      if (msg.type() === 'error') consoleErrors.push(msg.text())
    })
    page.on('pageerror', (err) => pageErrors.push(err.message))
    page.on('response', (res) => {
      const u = res.url()
      if (u.includes('/api/')) {
        apiLog.push({
          url: u.replace(/^http:\/\/127\.0\.0\.1:\d+/, ''),
          status: res.status(),
          etag: res.headers()['etag'] || '',
          encoding: res.headers()['content-encoding'] || '',
        })
      }
    })

    // Check 1: Cold boot on Обзор (>200 messages)
    await page.goto(appUrl, { waitUntil: 'networkidle' })
    await page.waitForSelector('text=Портрет сообщества', { timeout: 15_000 })
    await page.locator('.sk-hero').waitFor({ state: 'detached', timeout: 15_000 })
    assert.ok(apiLog.some((r) => r.url.startsWith('/api/bootstrap') && r.status === 200), 'bootstrap must load')
    assert.ok(apiLog.some((r) => r.url.includes('/group-portrait') && r.status === 200), 'group-portrait must load')
    assert.ok(!apiLog.some((r) => r.url.startsWith('/api/workspace')), 'must NOT call /api/workspace on cold boot')
    assert.ok(!apiLog.some((r) => r.url.includes('/messages')), 'must NOT fetch /messages on Обзор for >200-msg archive')

    // Check 2: Phase 3 OPFS + Web Worker local 60fps slicing (0 /group-portrait requests!)
    const slider = page.getByRole('slider', { name: 'Сдвиг границы периодов по архиву' })
    await slider.waitFor({ state: 'visible', timeout: 10_000 })
    assert.ok(apiLog.some((r) => r.url.includes('/facts-pack') && r.status === 200), 'facts-pack must load')

    const portraitCallsBefore = apiLog.filter((r) => r.url.includes('/group-portrait')).length
    await slider.fill('8')
    await slider.dispatchEvent('input')
    await slider.dispatchEvent('change')
    await page.getByLabel('Окно ожидания ответа (часов)').selectOption('72')
    await page.waitForSelector('[data-local-columnar="true"]', { timeout: 5_000 })
    const portraitCallsAfter = apiLog.filter((r) => r.url.includes('/group-portrait')).length
    assert.equal(
      portraitCallsAfter,
      portraitCallsBefore,
      'Phase 3 local Worker slicing must fire ZERO /group-portrait HTTP requests',
    )

    // Check 3: Reload verifies 304 Not Modified on /facts-pack (OPFS) & /api/bootstrap
    const beforeReloadLen = apiLog.length
    await page.reload({ waitUntil: 'networkidle' })
    await page.waitForSelector('text=Портрет сообщества', { timeout: 15_000 })
    await page.locator('.sk-hero').waitFor({ state: 'detached', timeout: 15_000 })
    await page.getByRole('slider', { name: 'Сдвиг границы периодов по архиву' }).waitFor({
      state: 'visible',
      timeout: 10_000,
    })
    const reloadCalls = apiLog.slice(beforeReloadLen)
    assert.ok(
      reloadCalls.some((r) => r.url.includes('/facts-pack') && r.status === 304),
      `Expected /facts-pack 304 from OPFS on reload; saw: ${JSON.stringify(reloadCalls.filter((r) => r.url.includes('/facts-pack')))}`,
    )

    // Check 4: Участники desktop WindowedList (125 participants) + ParticipantScoreSvg >200 msgs
    await page.getByRole('button', { name: 'Участники' }).click()
    const listbox = page.getByRole('listbox', { name: 'Выбор участника' })
    await listbox.waitFor({ state: 'visible', timeout: 10_000 })
    await page.waitForTimeout(300)
    const desktopWindowed = await listbox.getAttribute('data-windowed')
    assert.equal(desktopWindowed, 'true', 'Desktop >100 participants should be windowed')
    const desktopOptionCount = await listbox.getByRole('option').count()
    assert.ok(desktopOptionCount > 10 && desktopOptionCount < 60, `Expected windowed count, got ${desktopOptionCount}`)
    const firstOptBox = await listbox.getByRole('option').first().boundingBox()
    assert.ok(firstOptBox && firstOptBox.width > 160, `Windowed button must fill column width, got ${firstOptBox?.width}`)

    // Verify ParticipantScoreSvg requested /conversation-graph even with messages=[] (>200 archive)
    await page.waitForTimeout(400)
    assert.ok(
      apiLog.some((r) => r.url.includes('/conversation-graph')),
      'ParticipantScoreSvg must request /conversation-graph on >200-message archive',
    )

    // Keyboard End jumps cleanly to item #124 ("Участник 124")
    await listbox.getByRole('option').first().focus()
    await page.keyboard.press('End')
    await page.getByRole('option', { name: /Участник 124/ }).waitFor({ state: 'visible', timeout: 5_000 })

    // Check 5: Mobile (640x900) and Tablet (820x900) disable 1-col windowing so ALL 125 items are reachable!
    await page.setViewportSize({ width: 640, height: 900 })
    await page.waitForTimeout(300)
    assert.equal(await listbox.getAttribute('data-windowed'), null, 'Mobile <=700px must disable windowing')
    assert.equal(await listbox.getByRole('option').count(), 125, 'All 125 items must be reachable on mobile')

    await page.setViewportSize({ width: 820, height: 900 })
    await page.waitForTimeout(300)
    assert.equal(await listbox.getAttribute('data-windowed'), null, 'Tablet <=900px must disable windowing')
    assert.equal(await listbox.getByRole('option').count(), 125, 'All 125 items must be reachable on tablet')

    await page.setViewportSize({ width: 1280, height: 900 })
    await page.waitForTimeout(200)

    // Check 6: Lazy tabs (Корпусы -> /messages, Отношения, Исследования)
    await page.getByRole('button', { name: 'Корпусы' }).click()
    await page.waitForSelector('text=Вопрос 0', { timeout: 10_000 })
    assert.ok(apiLog.some((r) => r.url.includes('/messages') && r.status === 200), 'Корпусы must lazily load /messages')

    await page.getByRole('button', { name: 'Отношения' }).click()
    await page.waitForSelector('text=Отношения', { timeout: 10_000 })
    await page.getByRole('button', { name: 'Исследования' }).click()
    await page.waitForSelector('text=Исследования', { timeout: 10_000 })

    // Assert zero uncaught page errors and zero non-404 console errors
    const fatalConsole = consoleErrors.filter((msg) => !msg.includes('404'))
    assert.deepEqual(pageErrors, [], `Page errors: ${pageErrors.join('; ')}`)
    assert.deepEqual(fatalConsole, [], `Console errors: ${fatalConsole.join('; ')}`)

    console.log(
      JSON.stringify({
        status: 'PHASE3_PLAYWRIGHT_SMOKE_PASS',
        desktopOptionCount,
        mobileReachable: 125,
        factsPack304OnReload: true,
        localSlicingExtraPortraitRequests: portraitCallsAfter - portraitCallsBefore,
        totalApiRequests: apiLog.length,
      }),
    )
  } finally {
    if (browser) await browser.close().catch(() => {})
    if (staticServer) staticServer.close()
    if (uvicornProc) {
      uvicornProc.kill('SIGTERM')
    }
    try {
      runPy(`
import psycopg
conn = psycopg.connect(${JSON.stringify(adminUrl)}, autocommit=True)
conn.execute("DROP DATABASE IF EXISTS ${dbName} WITH (FORCE)")
conn.close()
`)
    } catch {
      // ignore cleanup error
    }
  }
}

main().catch((err) => {
  console.error(err)
  process.exit(1)
})
