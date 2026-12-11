import { describe, expect, it } from 'vitest'

import { bridgeDesktopEnv } from './desktop-env-bridge'

describe('bridgeDesktopEnv', () => {
  it('copies HANEKA_DESKTOP_* onto the legacy HERMES_DESKTOP_* names, new wins', () => {
    const env: NodeJS.ProcessEnv = {
      HANEKA_DESKTOP_USER_DATA_DIR: '/new',
      HERMES_DESKTOP_USER_DATA_DIR: '/old',
      HERMES_DESKTOP_VARIANT: 'dev',
      HANEKA_DESKTOP_HERMES: '/bin/hasu',
      HANEKA_DESKTOP_ISOLATED_BACKEND: '1',
      UNRELATED: 'x'
    }
    bridgeDesktopEnv(env)
    expect(env.HERMES_DESKTOP_USER_DATA_DIR).toBe('/new')
    expect(env.HERMES_DESKTOP_VARIANT).toBe('dev')
    expect(env.HERMES_DESKTOP_HERMES).toBe('/bin/hasu')
    expect(env.HERMES_DESKTOP_ISOLATED_BACKEND).toBe('1')
    expect(env.UNRELATED).toBe('x')
  })

  it('is a no-op when no HANEKA_DESKTOP_* is set (legacy launch scripts unaffected)', () => {
    const env: NodeJS.ProcessEnv = { HERMES_DESKTOP_CDP_PORT: '9222' }
    bridgeDesktopEnv(env)
    expect(env).toEqual({ HERMES_DESKTOP_CDP_PORT: '9222' })
  })
})
