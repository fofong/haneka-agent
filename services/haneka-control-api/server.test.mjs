import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { mkdtemp, readFile, rm } from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { test } from 'node:test'

const root = path.resolve(import.meta.dirname)

test('health and bounded, redacted report intake', async () => {
  const data = await mkdtemp(path.join(os.tmpdir(), 'haneka-api-'))
  const port = 20_000 + Math.floor(Math.random() * 20_000)
  const child = spawn(process.execPath, [path.join(root, 'server.mjs')], {
    env: { ...process.env, HASU_API_HOST: '127.0.0.1', HASU_API_PORT: String(port), HASU_API_DATA_DIR: data },
    stdio: ['ignore', 'pipe', 'pipe']
  })
  try {
    let ready = false
    for (let i = 0; i < 50; i += 1) {
      try {
        const response = await fetch(`http://127.0.0.1:${port}/api/v1/health`)
        if (response.ok) { ready = true; break }
      } catch { await delay(50) }
    }
    assert.equal(ready, true)
    const created = await fetch(`http://127.0.0.1:${port}/api/v1/reports`, {
      method: 'POST', headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ app_version: '0.1', platform: 'macOS', route: '/settings', actual: 'api_key=sk-secretvalue12345', reproduction: 'fails' })
    })
    assert.equal(created.status, 201)
    const stored = await readFile(path.join(data, 'reports.jsonl'), 'utf8')
    assert.match(stored, /\[REDACTED\]/)
    assert.doesNotMatch(stored, /sk-secretvalue12345/)
    assert.equal((await fetch(`http://127.0.0.1:${port}/api/v1/reports`)).status, 405)
      const limited = await fetch(`http://127.0.0.1:${port}/api/v1/reports`, {
        method: 'POST', headers: { 'content-type': 'application/json', 'x-real-ip': 'test-client' },
        body: JSON.stringify({ actual: 'one' })
      })
      assert.equal(limited.status, 201)
      for (let i = 0; i < 4; i += 1) {
        await fetch(`http://127.0.0.1:${port}/api/v1/reports`, {
          method: 'POST', headers: { 'content-type': 'application/json', 'x-real-ip': 'test-client' },
          body: JSON.stringify({ actual: `limited-${i}` })
        })
      }
      const rateLimited = await fetch(`http://127.0.0.1:${port}/api/v1/reports`, {
        method: 'POST', headers: { 'content-type': 'application/json', 'x-real-ip': 'test-client' },
        body: JSON.stringify({ actual: 'over-limit' })
      })
      assert.equal(rateLimited.status, 429)
    const bad = await fetch(`http://127.0.0.1:${port}/api/v1/reports`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: '{}' })
    assert.equal(bad.status, 400)
  } finally {
    child.kill('SIGTERM')
    await new Promise(resolve => child.once('exit', resolve))
    await rm(data, { recursive: true, force: true })
  }
})
