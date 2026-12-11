export function createRateLimiter({ windowMs = 60_000, maxRequests = 5, maxEntries = 10_000, now = Date.now } = {}) {
  const windows = new Map()

  return {
    allow(key) {
      const timestamp = now()
      const current = windows.get(key)
      if (current && timestamp - current.started < windowMs) {
        current.count += 1
        return current.count <= maxRequests
      }

      if (current) windows.delete(key)
      if (windows.size >= maxEntries) {
        for (const [candidate, window] of windows) {
          if (timestamp - window.started >= windowMs) windows.delete(candidate)
        }
        if (windows.size >= maxEntries) return false
      }

      windows.set(key, { started: timestamp, count: 1 })
      return true
    },
    get size() {
      return windows.size
    }
  }
}
