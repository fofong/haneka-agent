export function platformDefaultHermesHome(
  home: string,
  env?: NodeJS.ProcessEnv,
  platform?: NodeJS.Platform,
): string

export function resolveDesktopUserData(defaultPath: string, env?: NodeJS.ProcessEnv): string

export interface HermesHomeOptions {
  home: string
  env?: NodeJS.ProcessEnv
  platform?: NodeJS.Platform
  directoryExists?: (directory: string) => boolean
  readWindowsHome?: () => string | null
}

export function resolveDesktopHermesHome(options: HermesHomeOptions): string
export function resolveProductHermesHome(options: HermesHomeOptions & { appData: string; identity: { hasu?: boolean; appNamePascal: string; userDataDirectoryName?: string } }): string
export function migrateLegacyPrivateHome(options: { appData: string; appNamePascal: string; existsSync: (p: string) => boolean; renameSync: (from: string, to: string) => void }): string | null
