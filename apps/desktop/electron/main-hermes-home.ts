// The desktop agent home the desktop main process runs against, resolved once at boot.
// Resolving it here also registers it with the file-preview read guard, so the
// home's (and every profile's) credential stores are refused before any IPC
// read can be served.

import { existsSync, renameSync } from 'node:fs'

import { migrateLegacyPrivateHome, resolveProductHermesHome } from './data-paths'
import { directoryExists } from './fs-probes'
import { setSensitiveHermesHome } from './hardening'
import { PRODUCT_IDENTITY } from './product-identity'
import { readWindowsUserEnvVar } from './windows-user-env'

export function resolveMainHermesHome(home: string, appData: string): string {
  // A failed rename must surface before startup can create an empty home.
  if (PRODUCT_IDENTITY.hasu && !process.env.HANEKA_HOME) {
    migrateLegacyPrivateHome({ appData, appNamePascal: PRODUCT_IDENTITY.userDataDirectoryName, existsSync, renameSync })
  }

  const hermesHome = resolveProductHermesHome({
    home,
    appData,
    identity: PRODUCT_IDENTITY,
    directoryExists,
    readWindowsHome: (): string | null => readWindowsUserEnvVar('HERMES_HOME')
  })

  // Backend children and all subprocess probes must inherit the resolved
  // product root, never the machine's ambient Haneka root.
  if (PRODUCT_IDENTITY.hasu) {
    process.env.HERMES_HOME = hermesHome
    process.env.HANEKA_HOME = hermesHome
    // The ambient store belongs to the upstream Haneka install. Bundled Haneka
    // payloads pass their own runtime dir explicitly at spawn time.
    delete process.env.HERMES_RUNTIME_DIR
  }

  setSensitiveHermesHome(hermesHome)

  return hermesHome
}
