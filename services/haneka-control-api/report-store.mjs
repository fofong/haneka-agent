import { appendFileSync, existsSync, readFileSync, renameSync, statSync, writeFileSync } from 'node:fs'
import path from 'node:path'
import { randomUUID } from 'node:crypto'

export const DEFAULT_RETENTION_DAYS = 90
export const MAX_REPORT_STORE_BYTES = 50 * 1024 * 1024

function reportRetentionDays(value = process.env.HASU_API_RETENTION_DAYS) {
  if (value === undefined || value === '') return DEFAULT_RETENTION_DAYS
  const days = Number(value)
  if (!Number.isInteger(days) || days < 30 || days > 3650) {
    throw new Error('HASU_API_RETENTION_DAYS must be an integer from 30 to 3650.')
  }
  return days
}

export function createReportStore(file, { now = Date.now, retentionDays = reportRetentionDays(), maxBytes = MAX_REPORT_STORE_BYTES } = {}) {
  let lastPruned = 0

  function prune() {
    if (!existsSync(file)) return
    if (statSync(file).size > maxBytes) throw new Error('Report store exceeds its configured disk cap; preserve it for manual review.')
    const threshold = now() - retentionDays * 24 * 60 * 60 * 1000
    const original = readFileSync(file, 'utf8')
    const retained = original.split('\n').filter(line => {
      if (!line) return false
      try {
        const createdAt = Date.parse(JSON.parse(line).created_at)
        return !Number.isFinite(createdAt) || createdAt >= threshold
      } catch {
        return true
      }
    })
    const output = retained.length ? `${retained.join('\n')}\n` : ''
    const temporary = path.join(path.dirname(file), `.reports-${randomUUID()}.tmp`)
    writeFileSync(temporary, output, { mode: 0o600 })
    renameSync(temporary, file)
  }

  return {
    append(report) {
      const timestamp = now()
      if (timestamp - lastPruned >= 24 * 60 * 60 * 1000) {
        prune()
        lastPruned = timestamp
      }
      const line = `${JSON.stringify(report)}\n`
      const currentBytes = existsSync(file) ? statSync(file).size : 0
      if (currentBytes + Buffer.byteLength(line) > maxBytes) return false
      appendFileSync(file, line, { mode: 0o600 })
      return true
    },
    prune
  }
}
