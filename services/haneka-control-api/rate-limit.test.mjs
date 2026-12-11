import assert from 'node:assert/strict'
import { test } from 'node:test'

import { createRateLimiter } from './rate-limit.mjs'

test('limits each key and releases its slot after the window expires', () => {
  let time = 0
  const limiter = createRateLimiter({ maxRequests: 2, maxEntries: 2, now: () => time })

  assert.equal(limiter.allow('a'), true)
  assert.equal(limiter.allow('a'), true)
  assert.equal(limiter.allow('a'), false)
  assert.equal(limiter.allow('b'), true)
  assert.equal(limiter.allow('c'), false)
  assert.equal(limiter.size, 2)

  time = 60_000
  assert.equal(limiter.allow('c'), true)
  assert.equal(limiter.size, 1)
})
