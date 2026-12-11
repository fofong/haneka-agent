import { createServer } from 'node:http'
import { mkdirSync } from 'node:fs'
import path from 'node:path'
import { randomUUID } from 'node:crypto'
import { createRateLimiter } from './rate-limit.mjs'
import { createReportStore } from './report-store.mjs'

const host = process.env.HASU_API_HOST || '127.0.0.1'
const port = Number(process.env.HASU_API_PORT || 8790)
const dataDir = process.env.HANEKA_API_DATA_DIR || process.env.HASU_API_DATA_DIR || '/var/lib/hasu-control-api'
const dataFile = path.join(dataDir, 'reports.jsonl')
const bodyLimit = 16 * 1024
const maxField = 3000
const reportRateLimit = createRateLimiter()

mkdirSync(dataDir, { recursive: true, mode: 0o700 })
const reports = createReportStore(dataFile)

function json(res, status, value) {
  const body = JSON.stringify(value)
  res.writeHead(status, { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store', 'content-length': Buffer.byteLength(body), 'x-content-type-options': 'nosniff' })
  res.end(body)
}

function readBody(req) {
  return new Promise((resolve, reject) => {
    let size = 0
    const chunks = []
    req.on('data', chunk => {
      size += chunk.length
      if (size > bodyLimit) {
        reject(new Error('too_large'))
        req.destroy()
        return
      }
      chunks.push(chunk)
    })
    req.on('end', () => resolve(Buffer.concat(chunks).toString('utf8')))
    req.on('error', reject)
  })
}

function field(value, limit = maxField) {
  if (typeof value !== 'string') return ''
  return value.replace(/\u0000/g, '').trim().slice(0, limit)
}

function redacted(value) {
  return field(value)
    .replace(/\b(sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9_]{20,}|Bearer\s+[^\s"']+)/gi, '[REDACTED]')
    .replace(/((?:api[_-]?key|token|password|secret)\s*[:=]\s*)[^\s,;]+/gi, '$1[REDACTED]')
}

function normalize(input) {
  if (!input || typeof input !== 'object' || Array.isArray(input)) throw new Error('invalid')
  const report = {
    id: randomUUID(),
    created_at: new Date().toISOString(),
    app_version: field(input.app_version, 80),
    platform: field(input.platform, 80),
    route: field(input.route, 180),
    error_code: field(input.error_code, 120),
    reproduction: redacted(input.reproduction),
    expected: redacted(input.expected),
    actual: redacted(input.actual)
  }
  if (!report.reproduction && !report.actual) throw new Error('empty')
  return report
}

const server = createServer(async (req, res) => {
  const url = new URL(req.url || '/', 'http://127.0.0.1')
  const pathname = url.pathname.replace(/^\/(?:haneka|hasu)(?=\/)/, '')
  if (pathname === '/api/v1/health' && req.method === 'GET') {
    json(res, 200, { ok: true, service: 'haneka-control-api', version: 1 })
    return
  }
  if (pathname !== '/api/v1/reports') {
    json(res, 404, { error: 'not_found' })
    return
  }
  if (req.method !== 'POST') {
    json(res, 405, { error: 'method_not_allowed' })
    return
  }
  const ip = field(req.headers['x-real-ip'], 80) || req.socket.remoteAddress || 'unknown'
  if (!reportRateLimit.allow(ip)) {
    json(res, 429, { error: 'rate_limited' })
    return
  }
  if (!String(req.headers['content-type'] || '').toLowerCase().startsWith('application/json')) {
    json(res, 415, { error: 'json_required' })
    return
  }
  try {
    const report = normalize(JSON.parse(await readBody(req)))
    if (!reports.append(report)) {
      json(res, 507, { error: 'report_storage_full' })
      return
    }
    json(res, 201, { ok: true, report_id: report.id })
  } catch (error) {
    if (error.message === 'too_large') {
      if (!res.headersSent) json(res, 413, { error: 'payload_too_large' })
      return
    }
    if (['ENOSPC', 'EACCES', 'EROFS'].includes(error.code) || error.message.startsWith('Report store')) {
      json(res, 503, { error: 'report_storage_unavailable' })
      return
    }
    json(res, 400, { error: 'invalid_report' })
  }
})

server.listen(port, host, () => process.stdout.write(`haneka-control-api listening on ${host}:${port}\n`))
server.requestTimeout = 10_000
server.headersTimeout = 12_000
server.keepAliveTimeout = 5_000

function stop() {
  server.close(() => process.exit(0))
  setTimeout(() => process.exit(1), 5000).unref()
}
process.on('SIGTERM', stop)
process.on('SIGINT', stop)
