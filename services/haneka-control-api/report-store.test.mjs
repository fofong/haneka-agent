import assert from 'node:assert/strict'
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import { test } from 'node:test'

import { createReportStore, DEFAULT_RETENTION_DAYS } from './report-store.mjs'

test('report store prunes expired records and preserves malformed lines for manual review', async () => {
  const directory = await mkdtemp(path.join(os.tmpdir(), 'haneka-report-store-'))
  const file = path.join(directory, 'reports.jsonl')
  const now = Date.parse('2026-11-17T00:00:00.000Z')
  try {
    await writeFile(file, [
      JSON.stringify({ created_at: '2026-01-01T00:00:00.000Z', id: 'expired' }),
      JSON.stringify({ created_at: '2026-10-01T00:00:00.000Z', id: 'current' }),
      '{damaged-line',
      ''
    ].join('\n'))
    const store = createReportStore(file, { now: () => now, retentionDays: DEFAULT_RETENTION_DAYS })
    store.prune()
    const contents = await readFile(file, 'utf8')
    assert.doesNotMatch(contents, /expired/)
    assert.match(contents, /current/)
    assert.match(contents, /damaged-line/)
  } finally {
    await rm(directory, { recursive: true, force: true })
  }
})

test('report store enforces its configured disk cap', async () => {
  const directory = await mkdtemp(path.join(os.tmpdir(), 'haneka-report-store-'))
  const file = path.join(directory, 'reports.jsonl')
  try {
    const store = createReportStore(file, { retentionDays: 30, maxBytes: 70 })
    assert.equal(store.append({ id: 'one', created_at: new Date().toISOString() }), true)
    assert.equal(store.append({ id: 'two', created_at: new Date().toISOString() }), false)
    assert.equal((await readFile(file, 'utf8')).includes('one'), true)
  } finally {
    await rm(directory, { recursive: true, force: true })
  }
})
