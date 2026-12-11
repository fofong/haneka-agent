import { describe, expect, it, vi } from 'vitest'

import { createInstalledRuntimeGate, resolveProductRuntimeOverrides } from './backend-resolution'

const ROOT = '/home/u/.hermes/hermes-agent'
const active = { label: 'active runtime' }

function gate(env: NodeJS.ProcessEnv) {
  const log = vi.fn()

  return { log, runtime: createInstalledRuntimeGate(env, log) }
}

describe('installed runtime gate', () => {
  it('uses the installed runtime without the flag', async () => {
    const { runtime } = gate({})
    const probe = vi.fn(async () => active)

    await expect(runtime.resolve(ROOT, probe)).resolves.toBe(active)
    expect(probe).toHaveBeenCalledOnce()
  })

  it('skips the installed runtime without probing it when HERMES_DESKTOP_IGNORE_EXISTING=1', async () => {
    const { log, runtime } = gate({ HERMES_DESKTOP_IGNORE_EXISTING: '1' })
    const probe = vi.fn(async () => active)

    await expect(runtime.resolve(ROOT, probe)).resolves.toBeNull()
    expect(probe).not.toHaveBeenCalled()
    expect(log).toHaveBeenCalledWith(expect.stringContaining(ROOT))
  })

  it('honours only the value the CLI exports', async () => {
    for (const value of ['0', 'true', '']) {
      const { runtime } = gate({ HERMES_DESKTOP_IGNORE_EXISTING: value })

      await expect(runtime.resolve(ROOT, async () => active)).resolves.toBe(active)
    }
  })

  it('uses the runtime this launch installed so the post-install re-resolve does not reinstall', async () => {
    const { runtime } = gate({ HERMES_DESKTOP_IGNORE_EXISTING: '1' })
    const probe = vi.fn(async () => active)
    // main.ts: resolveHermesBackend's ACTIVE_HERMES_ROOT rung, else bootstrap-needed.
    const resolveHermesBackend = async () => (await runtime.resolve(ROOT, probe)) ?? 'bootstrap-needed'

    await expect(resolveHermesBackend()).resolves.toBe('bootstrap-needed')
    expect(probe).not.toHaveBeenCalled()
    // main.ts ensureRuntime: the re-resolve after a successful bootstrap.
    await expect(runtime.afterInstall(resolveHermesBackend)).resolves.toBe(active)
    // Later resolves (pool backends, TUI resume) keep the new runtime too.
    await expect(resolveHermesBackend()).resolves.toBe(active)
    expect(probe).toHaveBeenCalledTimes(2)
  })

  it('reads the flag at resolve time', async () => {
    const env: NodeJS.ProcessEnv = {}
    const { runtime } = gate(env)

    env.HERMES_DESKTOP_IGNORE_EXISTING = '1'
    await expect(runtime.resolve(ROOT, async () => active)).resolves.toBeNull()
  })
})

describe('product runtime overrides', () => {
  it('keeps Haneka overrides separate from ambient Haneka desktop settings', () => {
    expect(
      resolveProductRuntimeOverrides(
        {
          HERMES_DESKTOP_HERMES: '/hermes/bin/hermes',
          HERMES_DESKTOP_HERMES_ROOT: '/hermes/source',
          HERMES_DESKTOP_IGNORE_EXISTING: '1'
        },
        true
      )
    ).toEqual({ hermesCommand: undefined, hermesRoot: undefined, ignoreExisting: undefined })
  })

  it('accepts Haneka-specific overrides and preserves Haneka behavior', () => {
    expect(
      resolveProductRuntimeOverrides(
        {
          HANEKA_DESKTOP_HERMES: '/hasu/bin/hermes',
          HANEKA_DESKTOP_HERMES_ROOT: '/hasu/source',
          HANEKA_DESKTOP_IGNORE_EXISTING: '1',
          HERMES_DESKTOP_HERMES: '/hermes/bin/hermes'
        },
        true
      )
    ).toEqual({
      hermesCommand: '/hasu/bin/hermes',
      hermesRoot: '/hasu/source',
      ignoreExisting: '1'
    })
    expect(resolveProductRuntimeOverrides({ HERMES_DESKTOP_HERMES: '/hermes/bin/hermes' }, false)).toEqual({
      hermesCommand: '/hermes/bin/hermes',
      hermesRoot: undefined,
      ignoreExisting: undefined
    })
  })
})
