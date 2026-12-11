/**
 * HANEKA_DESKTOP_* is the canonical Desktop launch environment; HERMES_DESKTOP_* is the
 * legacy spelling that existing launcher scripts (`hermes desktop`, install scripts,
 * e2e harnesses) still set. This bridge copies HANEKA_DESKTOP_* (and the retired
 * HASU_DESKTOP_* spelling) onto the legacy names — the new name wins when both are
 * present — so every existing reader and every child process spawned afterwards
 * (backend, updater, terminals) sees one consistent value.
 *
 * Imported as the FIRST module of electron/entry.ts so it runs before any other
 * module's top-level env reads and before `main` spawns anything. Node builtins only:
 * importing this module must never pull app code in early.
 */
export function bridgeDesktopEnv(env: NodeJS.ProcessEnv): void {
  // Retired spellings first so the canonical HANEKA_ name wins when both are set.
  for (const prefix of ['HASU_', 'HANEKA_']) {
    for (const key of Object.keys(env)) {
      if (key.startsWith(`${prefix}DESKTOP_`)) {
        env[`HERMES_${key.slice(prefix.length)}`] = env[key]
      }
    }
  }
}

bridgeDesktopEnv(process.env)
