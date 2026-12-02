/**
 * HASU_DESKTOP_* is the canonical Desktop launch environment; HERMES_DESKTOP_* is the
 * legacy spelling that existing launcher scripts (`hermes desktop`, install scripts,
 * e2e harnesses) still set. This bridge copies HASU_DESKTOP_* onto the legacy names —
 * the new name wins when both are present — so every existing reader and every child
 * process spawned afterwards (backend, updater, terminals) sees one consistent value.
 *
 * Imported as the FIRST module of electron/entry.ts so it runs before any other
 * module's top-level env reads and before `main` spawns anything. Node builtins only:
 * importing this module must never pull app code in early.
 */
export function bridgeDesktopEnv(env: NodeJS.ProcessEnv): void {
  for (const key of Object.keys(env)) {
    if (key.startsWith('HASU_DESKTOP_')) {
      env[`HERMES_${key.slice('HASU_'.length)}`] = env[key]
    }
  }
}

bridgeDesktopEnv(process.env)
