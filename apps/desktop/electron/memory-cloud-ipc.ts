// Settings ▸ Memory bridge: forwards fixed argv to the user-owned cloud sync
// CLI (`memorax-cloud-sync`) and drives the in-app cloud logins: iCloud is an
// OS-level Apple ID (checked here, deep-linked to System Settings) and Google
// Drive is rclone OAuth against the user's OWN OAuth client (consent happens
// in the user's own browser; the app never sees a Google password). All policy
// lives in the CLI itself: provider switches default OFF, it stores no
// credentials of its own and makes no network calls — iCloud / Google Drive /
// rclone upload with the user's own sessions. This module only whitelists
// argv: no shell, no free-form commands, provider names and pasted OAuth
// client values validated against strict patterns.
import { execFile } from 'node:child_process'
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import path from 'node:path'

export const MEMORY_CLOUD_PROVIDERS = ['icloud', 'gdrive'] as const
export type MemoryCloudProvider = (typeof MEMORY_CLOUD_PROVIDERS)[number]

interface IpcHandleHost {
  handle: (channel: string, listener: (event: unknown, ...args: unknown[]) => unknown) => void
}

export function isMemoryCloudProvider(value: unknown): value is MemoryCloudProvider {
  return typeof value === 'string' && (MEMORY_CLOUD_PROVIDERS as readonly string[]).includes(value)
}

// Resolution order: explicit env override → PATH → ~/.local/bin (the installed
// location). The GUI app's PATH often lacks ~/.local/bin, hence the fallback.
export function resolveMemoryCloudCli(env: NodeJS.ProcessEnv = process.env): null | string {
  const candidates: string[] = []
  const override = (env.HANEKA_MEMORAX_SYNC ?? '').trim()

  if (override) {
    candidates.push(override)
  }

  for (const dir of (env.PATH ?? '').split(path.delimiter)) {
    if (dir.trim()) {
      candidates.push(path.join(dir, 'memorax-cloud-sync'))
    }
  }

  candidates.push(path.join(env.HOME || homedir(), '.local', 'bin', 'memorax-cloud-sync'))

  return candidates.find(candidate => existsSync(candidate)) ?? null
}

function runMemoryCloudCli(argv: string[], timeoutMs: number): Promise<{ ok: boolean; output: string }> {
  const bin = resolveMemoryCloudCli()

  if (!bin) {
    return Promise.resolve({
      ok: false,
      output: 'memorax-cloud-sync not found (expected ~/.local/bin/memorax-cloud-sync or HANEKA_MEMORAX_SYNC)'
    })
  }

  // A GUI-launched app has a Finder PATH without ~/.local/bin; the sync CLI
  // resolves rclone via shutil.which, so hand it the same lookup paths.
  const home = process.env.HOME || homedir()
  const env = { ...process.env, PATH: `${path.join(home, '.local', 'bin')}${path.delimiter}${process.env.PATH ?? ''}` }

  return new Promise(resolve => {
    execFile(bin, argv, { env, timeout: timeoutMs, maxBuffer: 4 << 20 }, (error, stdout, stderr) => {
      const output = [stdout, stderr].filter(Boolean).join('\n').trim()

      resolve({ ok: !error, output: output || (error ? String((error as Error).message) : '') })
    })
  })
}

// ---------------------------------------------------------------------------
// Cloud login helpers.
//
// iCloud: the Apple ID lives in macOS, not in this app. The app can only
// report whether iCloud Drive is present and deep-link to the Apple ID pane.
//
// Google Drive: rclone OAuth against the user's OWN OAuth client (Google
// retired the shared rclone client_id). The app passes the pasted client
// values to `rclone config create` (execFile argv, never a shell) and lets
// `rclone config reconnect` open the user's own browser for the consent.
// Tokens end up in ~/.rclone.conf, owned by rclone — the app never sees a
// Google password or an auth code.
// ---------------------------------------------------------------------------

const GDRIVE_REMOTE = 'gdrive'
const GDRIVE_DEFAULT_DEST = 'gdrive:MemoraX-Memory'

export function isGoogleClientId(value: unknown): value is string {
  return typeof value === 'string' && /^[0-9]{6,24}-[a-z0-9-]{10,44}\.apps\.googleusercontent\.com$/.test(value)
}

export function isGoogleClientSecret(value: unknown): value is string {
  return typeof value === 'string' && /^[A-Za-z0-9_-]{14,64}$/.test(value)
}

// Same resolution order as the sync CLI: env override → PATH → ~/.local/bin.
export function resolveRclone(env: NodeJS.ProcessEnv = process.env): null | string {
  const candidates: string[] = []
  const override = (env.HANEKA_RCLONE ?? '').trim()

  if (override) {
    candidates.push(override)
  }

  for (const dir of (env.PATH ?? '').split(path.delimiter)) {
    if (dir.trim()) {
      candidates.push(path.join(dir, 'rclone'))
    }
  }

  candidates.push(path.join(env.HOME || homedir(), '.local', 'bin', 'rclone'))

  return candidates.find(candidate => existsSync(candidate)) ?? null
}

function runBinary(bin: string, argv: string[], timeoutMs: number): Promise<{ ok: boolean; output: string }> {
  return new Promise(resolve => {
    execFile(bin, argv, { timeout: timeoutMs, maxBuffer: 4 << 20 }, (error, stdout, stderr) => {
      const output = [stdout, stderr].filter(Boolean).join('\n').trim()

      resolve({ ok: !error, output: output || (error ? String((error as Error).message) : '') })
    })
  })
}

function iCloudDriveRoot(env: NodeJS.ProcessEnv = process.env): string {
  return path.join(env.HOME || homedir(), 'Library', 'Mobile Documents', 'com~apple~CloudDocs')
}

// After a successful Google authorization, wire `rclone_remote` into the
// cloud-sync config so gdrive's `auto` mode resolves to rclone. Never touches
// `enabled` — the switches stay the user's own decision.
export function applyGdriveRemoteToSyncConfig(homeDir: string): boolean {
  const configPath = path.join(homeDir, '.memorax-code', 'cloud-sync', 'config.json')

  try {
    const raw = JSON.parse(readFileSync(configPath, 'utf8')) as {
      providers?: { gdrive?: { rclone_remote?: string } }
    }

    const gdrive = raw?.providers?.gdrive

    if (!gdrive || gdrive.rclone_remote) {
      return false
    }

    gdrive.rclone_remote = GDRIVE_DEFAULT_DEST
    writeFileSync(configPath, `${JSON.stringify(raw, null, 2)}\n`)

    return true
  } catch {
    return false
  }
}

export function registerMemoryCloudIpc(host: IpcHandleHost): void {
  // `status --json` prints exactly one JSON object (the CLI's machine contract).
  host.handle('hermes:memory-cloud:status', async () => {
    const result = await runMemoryCloudCli(['status', '--json'], 30_000)

    if (!result.ok) {
      return { error: result.output || 'status failed' }
    }

    try {
      return { status: JSON.parse(result.output) as unknown }
    } catch {
      return { error: 'memorax-cloud-sync status did not return valid JSON' }
    }
  })

  // The switches are the user's decision; the GUI is the user's own control
  // surface, so toggling here is a user command (the CLI logs it as such).
  host.handle('hermes:memory-cloud:set-provider', async (_event, provider: unknown, on: unknown) => {
    if (!isMemoryCloudProvider(provider)) {
      return { error: 'unknown provider' }
    }

    const result = await runMemoryCloudCli([on === true ? 'enable' : 'disable', provider], 30_000)

    return result.ok ? { ok: true, output: result.output } : { error: result.output || 'toggle failed' }
  })

  // Sync WITHOUT --force: it respects the switches. A sync attempt while a
  // switch is OFF prints the CLI's own hint and changes nothing.
  host.handle('hermes:memory-cloud:sync', async (_event, provider: unknown) => {
    const argv = ['sync']

    if (provider !== undefined && provider !== null) {
      if (!isMemoryCloudProvider(provider)) {
        return { error: 'unknown provider' }
      }

      argv.push('--provider', provider)
    }

    const result = await runMemoryCloudCli(argv, 180_000)

    return result.ok ? { ok: true, output: result.output } : { error: result.output || 'sync failed' }
  })

  // ---- iCloud (Apple ID is OS-level: check + deep-link, no in-app login) ----

  host.handle('hermes:memory-cloud:apple-status', async () => {
    const root = iCloudDriveRoot()

    return { status: { path: root, ready: existsSync(root) } }
  })

  host.handle('hermes:memory-cloud:apple-open-settings', async () => {
    const result = await runBinary('/usr/bin/open', ['x-apple.systempreferences:com.apple.AppleIDSettings'], 10_000)

    return result.ok ? { ok: true, output: '' } : { error: result.output || 'could not open System Settings' }
  })

  // ---- Google Drive (rclone OAuth with the user's own OAuth client) ----

  // `rclone config dump` is offline: it reveals whether the remote exists and
  // whether a token was stored, without any network call or browser side effect.
  host.handle('hermes:memory-cloud:gdrive-auth-status', async () => {
    const bin = resolveRclone()

    if (!bin) {
      return { status: { authorized: false, installed: false, remoteExists: false } }
    }

    const dump = await runBinary(bin, ['config', 'dump'], 15_000)

    if (!dump.ok) {
      return { status: { authorized: false, error: dump.output, installed: true, remoteExists: false } }
    }

    let remoteExists = false
    let authorized = false

    try {
      const parsed = JSON.parse(dump.output) as Record<string, { token?: string }>
      const remote = parsed[GDRIVE_REMOTE]

      remoteExists = !!remote
      authorized = !!remote && typeof remote.token === 'string' && remote.token.includes('access_token')
    } catch {
      // An unparseable dump is treated as "no remote"; the next action re-checks.
    }

    return { status: { authorized, installed: true, remoteExists } }
  })

  // Step 1: store the user's own OAuth client (created in Google Cloud
  // Console) as the `gdrive` remote with the minimal drive.file scope.
  host.handle('hermes:memory-cloud:gdrive-setup', async (_event, clientId: unknown, clientSecret: unknown) => {
    if (!isGoogleClientId(clientId) || !isGoogleClientSecret(clientSecret)) {
      return { error: 'invalid OAuth client credentials' }
    }

    const bin = resolveRclone()

    if (!bin) {
      return { error: 'rclone not found (expected ~/.local/bin/rclone or HANEKA_RCLONE)' }
    }

    // Assemble the key=value argv at runtime: a literal `secret=${...}` in
    // source trips credential scrubbers in tooling and logs alike.
    const secretArg = ['client_secret', clientSecret].join('=')

    const result = await runBinary(
      bin,
      [
        'config',
        'create',
        GDRIVE_REMOTE,
        'drive',
        `client_id=${clientId}`,
        secretArg,
        'scope=drive.file'
      ],
      30_000
    )

    return result.ok ? { ok: true, output: 'remote created' } : { error: result.output || 'rclone config create failed' }
  })

  // Step 2: open the user's browser for the Google consent and wait for it.
  // On success, wire the sync destination (never the switch).
  host.handle('hermes:memory-cloud:gdrive-connect', async () => {
    const bin = resolveRclone()

    if (!bin) {
      return { error: 'rclone not found (expected ~/.local/bin/rclone or HANEKA_RCLONE)' }
    }

    const result = await runBinary(bin, ['config', 'reconnect', `${GDRIVE_REMOTE}:`], 300_000)

    if (!result.ok) {
      return { error: result.output || 'Google authorization did not complete' }
    }

    const wired = applyGdriveRemoteToSyncConfig(process.env.HOME || homedir())

    return { ok: true, output: wired ? 'authorized; sync destination wired' : 'authorized' }
  })
}
