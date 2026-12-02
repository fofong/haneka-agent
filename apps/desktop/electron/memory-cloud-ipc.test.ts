import { chmodSync, existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'

import { afterEach, describe, expect, it } from 'vitest'

import {
  applyGdriveRemoteToSyncConfig,
  isGoogleClientId,
  isGoogleClientSecret,
  isMemoryCloudProvider,
  type MemoryCloudProvider,
  registerMemoryCloudIpc,
  resolveMemoryCloudCli,
  resolveRclone
} from './memory-cloud-ipc'

type Handler = (event: unknown, ...args: unknown[]) => Promise<Record<string, unknown>>

function fakeHost(): { handlers: Map<string, Handler>; register: () => void } {
  const handlers = new Map<string, Handler>()

  return {
    handlers,
    register: () =>
      registerMemoryCloudIpc({
        handle: (channel, listener) => {
          handlers.set(channel, listener as Handler)
        }
      })
  }
}

describe('isMemoryCloudProvider', () => {
  it('accepts only the closed provider set', () => {
    expect(isMemoryCloudProvider('icloud')).toBe(true)
    expect(isMemoryCloudProvider('gdrive')).toBe(true)
    expect(isMemoryCloudProvider('vendor')).toBe(false)
    expect(isMemoryCloudProvider('rm -rf /')).toBe(false)
    expect(isMemoryCloudProvider(undefined)).toBe(false)
  })
})

describe('resolveMemoryCloudCli', () => {
  const sandbox = path.join(tmpdir(), `memcloud-${process.pid}-${Date.now()}`)

  afterEach(() => {
    rmSync(sandbox, { force: true, recursive: true })
  })

  it('prefers the env override, then PATH, then ~/.local/bin', () => {
    mkdirSync(sandbox, { recursive: true })
    const cli = path.join(sandbox, 'memorax-cloud-sync')
    writeFileSync(cli, '#!/bin/sh\necho ok\n')
    chmodSync(cli, 0o755)

    expect(resolveMemoryCloudCli({ HANEKA_MEMORAX_SYNC: cli, PATH: '' })).toBe(cli)
    expect(resolveMemoryCloudCli({ PATH: sandbox })).toBe(cli)
    // A missing override does not shadow a PATH hit.
    expect(resolveMemoryCloudCli({ HANEKA_MEMORAX_SYNC: path.join(sandbox, 'nope'), PATH: sandbox })).toBe(cli)
    // An empty HOME with no CLI installed resolves to nothing.
    const emptyHome = path.join(sandbox, 'empty-home')
    mkdirSync(emptyHome, { recursive: true })
    expect(resolveMemoryCloudCli({ PATH: '', HOME: emptyHome })).toBeNull()
  })
})

describe('registerMemoryCloudIpc', () => {
  const sandbox = path.join(tmpdir(), `memcloud-fake-${process.pid}-${Date.now()}`)

  function installFakeCli(body: string) {
    mkdirSync(sandbox, { recursive: true })
    const cli = path.join(sandbox, 'memorax-cloud-sync')
    writeFileSync(cli, `#!/bin/sh\ncat <<'EOFFAKE'\n${body}\nEOFFAKE\n`)
    chmodSync(cli, 0o755)
    process.env.HANEKA_MEMORAX_SYNC = cli
  }

  afterEach(() => {
    rmSync(sandbox, { force: true, recursive: true })
    delete process.env.HANEKA_MEMORAX_SYNC
  })

  it('status parses the single-JSON contract and rejects garbage', async () => {
    const host = fakeHost()
    host.register()
    installFakeCli('{"schema":"memorax_cloud_sync.v1","providers":{}}')

    const status = await host.handlers.get('hermes:memory-cloud:status')!({})

    expect(status.error).toBeUndefined()
    expect((status.status as { schema: string }).schema).toBe('memorax_cloud_sync.v1')

    installFakeCli('not json at all')
    const bad = await host.handlers.get('hermes:memory-cloud:status')!({})
    expect(bad.error).toContain('JSON')
  })

  it('refuses unknown providers before touching the CLI', async () => {
    const host = fakeHost()
    host.register()
    installFakeCli('{"schema":"memorax_cloud_sync.v1"}')

    const toggle = await host.handlers.get('hermes:memory-cloud:set-provider')!({}, 'evil', true)
    expect(toggle.error).toBe('unknown provider')

    const sync = await host.handlers.get('hermes:memory-cloud:sync')!({}, 'evil')
    expect(sync.error).toBe('unknown provider')
  })

  it('sync surfaces the CLI output (switch-off hint included)', async () => {
    const host = fakeHost()
    host.register()
    // Exit 1 like the real CLI does when a provider is not ready.
    const cli = path.join(sandbox, 'memorax-cloud-sync')
    mkdirSync(sandbox, { recursive: true })
    writeFileSync(cli, '#!/bin/sh\necho "icloud: switch is OFF" 1>&2\nexit 1\n')
    chmodSync(cli, 0o755)
    process.env.HANEKA_MEMORAX_SYNC = cli

    const result = await host.handlers.get('hermes:memory-cloud:sync')!({}, 'icloud' satisfies MemoryCloudProvider)
    expect(result.ok).toBeUndefined()
    expect(result.error).toContain('switch is OFF')
  })
})

describe('isGoogleClientId', () => {
  it('accepts only the Google OAuth client shape', () => {
    expect(isGoogleClientId('123456789012-abcdef0123456789abcdef012345.apps.googleusercontent.com')).toBe(true)
    expect(isGoogleClientId('123456-abcdefghijklmnopqrst.apps.googleusercontent.com')).toBe(true)
    expect(isGoogleClientId('')).toBe(false)
    expect(isGoogleClientId('123456789012-abc.apps.googleusercontent.com')).toBe(false)
    expect(isGoogleClientId('evil`rm -rf /`.apps.googleusercontent.com')).toBe(false)
    expect(isGoogleClientId('123456789012-abcdefghijklmnopqrst.apps.example.com')).toBe(false)
    expect(isGoogleClientId(undefined)).toBe(false)
  })
})

describe('isGoogleClientSecret', () => {
  it('accepts only opaque GOCSPX-style tokens', () => {
    expect(isGoogleClientSecret('GOCSPX-abcdefghijklmnop')).toBe(true)
    expect(isGoogleClientSecret('AbCdEfGhIjKlMnOpQrStUv')).toBe(true)
    expect(isGoogleClientSecret('short')).toBe(false)
    expect(isGoogleClientSecret('has space inside____')).toBe(false)
    expect(isGoogleClientSecret('injection; rm -rf /')).toBe(false)
    expect(isGoogleClientSecret(undefined)).toBe(false)
  })
})

describe('resolveRclone', () => {
  const sandbox = path.join(tmpdir(), `rclone-${process.pid}-${Date.now()}`)

  afterEach(() => {
    rmSync(sandbox, { force: true, recursive: true })
  })

  it('prefers the env override, then PATH, then ~/.local/bin', () => {
    mkdirSync(sandbox, { recursive: true })
    const bin = path.join(sandbox, 'rclone')
    writeFileSync(bin, '#!/bin/sh\necho ok\n')
    chmodSync(bin, 0o755)

    expect(resolveRclone({ HANEKA_RCLONE: bin, PATH: '' })).toBe(bin)
    expect(resolveRclone({ PATH: sandbox })).toBe(bin)
    const emptyHome = path.join(sandbox, 'empty-home')
    mkdirSync(emptyHome, { recursive: true })
    expect(resolveRclone({ PATH: '', HOME: emptyHome })).toBeNull()
  })
})

describe('applyGdriveRemoteToSyncConfig', () => {
  const sandbox = path.join(tmpdir(), `gdrive-wire-${process.pid}-${Date.now()}`)

  afterEach(() => {
    rmSync(sandbox, { force: true, recursive: true })
  })

  it('wires rclone_remote once and never touches enabled', () => {
    const dir = path.join(sandbox, '.memorax-code', 'cloud-sync')
    mkdirSync(dir, { recursive: true })
    const configPath = path.join(dir, 'config.json')
    writeFileSync(configPath, JSON.stringify({ providers: { gdrive: { enabled: false } } }))

    expect(applyGdriveRemoteToSyncConfig(sandbox)).toBe(true)

    const written = JSON.parse(readFileSync(configPath, 'utf8'))
    expect(written.providers.gdrive.rclone_remote).toBe('gdrive:MemoraX-Memory')
    expect(written.providers.gdrive.enabled).toBe(false)

    // Second run is a no-op: an existing destination is never overwritten.
    expect(applyGdriveRemoteToSyncConfig(sandbox)).toBe(false)
  })

  it('returns false when the config file is missing', () => {
    expect(applyGdriveRemoteToSyncConfig(sandbox)).toBe(false)
  })
})

describe('memory cloud login channels', () => {
  const sandbox = path.join(tmpdir(), `memlogin-${process.pid}-${Date.now()}`)

  function installFakeRclone(body: string) {
    mkdirSync(sandbox, { recursive: true })
    const bin = path.join(sandbox, 'rclone')
    writeFileSync(bin, `#!/bin/sh\n${body}\n`)
    chmodSync(bin, 0o755)
    process.env.HANEKA_RCLONE = bin
  }

  afterEach(() => {
    rmSync(sandbox, { force: true, recursive: true })
    delete process.env.HANEKA_RCLONE
  })

  it('gdrive-setup refuses invalid client values before touching rclone', async () => {
    const host = fakeHost()
    host.register()
    installFakeRclone('echo "$@" > ' + path.join(sandbox, 'argv.txt'))

    const bad = await host.handlers.get('hermes:memory-cloud:gdrive-setup')!({}, 'evil id', 'short')
    expect(bad.error).toContain('invalid')
    expect(existsSync(path.join(sandbox, 'argv.txt'))).toBe(false)
  })

  it('gdrive-setup passes fixed argv with the drive.file scope', async () => {
    const host = fakeHost()
    host.register()
    installFakeRclone('echo "$@" > ' + path.join(sandbox, 'argv.txt'))

    const ok = await host.handlers.get('hermes:memory-cloud:gdrive-setup')!(
      {},
      '123456-abcdefghijklmnopqrst.apps.googleusercontent.com',
      'GOCSPX-abcdefghijklmnop'
    )

    expect(ok.ok).toBe(true)

    const argv = readFileSync(path.join(sandbox, 'argv.txt'), 'utf8')
    expect(argv).toContain('config create gdrive drive')
    expect(argv).toContain('client_id=123456-abcdefghijklmnopqrst.apps.googleusercontent.com')
    expect(argv).toContain('scope=drive.file')
  })

  it('gdrive-auth-status reads the offline config dump', async () => {
    const host = fakeHost()
    host.register()
    installFakeRclone(`if [ "$1 $2" = "config dump" ]; then
  echo '{"gdrive":{"token":"{\\"access_token\\": \\"x\\"}","type":"drive"}}'
fi`)

    const result = await host.handlers.get('hermes:memory-cloud:gdrive-auth-status')!({})
    const status = result.status as { authorized?: boolean; installed?: boolean; remoteExists?: boolean }

    expect(status.installed).toBe(true)
    expect(status.remoteExists).toBe(true)
    expect(status.authorized).toBe(true)
  })

  it('apple-status reports not-ready for a home without iCloud Drive', async () => {
    const host = fakeHost()
    host.register()
    const home = path.join(sandbox, 'no-icloud-home')
    mkdirSync(home, { recursive: true })
    const savedHome = process.env.HOME
    process.env.HOME = home

    try {
      const result = await host.handlers.get('hermes:memory-cloud:apple-status')!({})
      const status = result.status as { path?: string; ready?: boolean }

      expect(status.ready).toBe(false)
      expect(status.path).toContain('com~apple~CloudDocs')
    } finally {
      process.env.HOME = savedHome
    }
  })
})
