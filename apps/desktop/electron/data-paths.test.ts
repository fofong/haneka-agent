import assert from 'node:assert/strict'
import os from 'node:os'
import path from 'node:path'

import { afterEach, test, vi } from 'vitest'

import {
  migrateLegacyPrivateHome,
  platformDefaultHermesHome,
  resolveDesktopHermesHome,
  resolveDesktopUserData,
  resolveProductHermesHome
} from './data-paths'
import { controlSocketPath } from './ssh-connection'

afterEach((): void => {
  vi.unstubAllEnvs()
})

test.skipIf(process.platform === 'win32')('local SSH sockets use the suffixed default root', (): void => {
  vi.stubEnv('HERMES_DATA_DIR_SUFFIX', 'magic-test')
  const socket: string = controlSocketPath('user', 'host', 22)

  assert.equal(path.dirname(socket), path.join(platformDefaultHermesHome(os.homedir()), 'desktop-ssh'))
})

test('default data roots append the suffix literally on each platform', (): void => {
  for (const platform of ['linux', 'darwin', 'win32'] as const) {
    const paths: typeof path = platform === 'win32' ? path.win32 : path.posix
    const home: string = platform === 'win32' ? 'C:\\Users\\test' : '/home/test'
    const local: string = paths.join(home, 'AppData', 'Local')
    const userData: string = paths.join(home, 'app-data', 'Haneka')
    const base: string = platform === 'win32' ? paths.join(local, 'hermes') : paths.join(home, '.hermes')

    for (const suffix of ['', '-asdfasdf', 'magic-test', ' spaced ']) {
      const env: NodeJS.ProcessEnv = { LOCALAPPDATA: local, HERMES_DATA_DIR_SUFFIX: suffix }

      assert.equal(platformDefaultHermesHome(home, env, platform), base + suffix)
      assert.equal(resolveDesktopUserData(userData, env), userData + suffix)
      assert.equal(
        resolveDesktopHermesHome({ home, env, platform, directoryExists: (): boolean => false }),
        base + suffix
      )
    }
  }
})

test('explicit homes and userData retain precedence, and suffixed Windows homes never use legacy state', (): void => {
  const home: string = '/home/test'

  const env: NodeJS.ProcessEnv = {
    HERMES_DATA_DIR_SUFFIX: 'magic-test',
    HERMES_HOME: '/explicit/home',
    HERMES_DESKTOP_USER_DATA_DIR: '/explicit/electron'
  }

  assert.equal(resolveDesktopUserData('/default/electron', env), path.resolve(env.HERMES_DESKTOP_USER_DATA_DIR!))
  assert.equal(resolveDesktopHermesHome({ home, env, platform: 'linux' }), env.HERMES_HOME)
  delete env.HERMES_HOME
  assert.equal(resolveDesktopHermesHome({ home, env, platform: 'linux' }), '/explicit/electron/hermes-home')

  const windowsHome: string = 'C:\\Users\\test'
  const windowsEnv: NodeJS.ProcessEnv = { HERMES_DATA_DIR_SUFFIX: 'magic-test' }
  const expected: string = path.win32.join(windowsHome, 'AppData', 'Local', 'hermesmagic-test')

  assert.equal(
    resolveDesktopHermesHome({
      home: windowsHome,
      env: windowsEnv,
      platform: 'win32',
      directoryExists: (): boolean => true
    }),
    expected
  )
  assert.equal(
    resolveDesktopHermesHome({
      home: windowsHome,
      env: windowsEnv,
      platform: 'win32',
      readWindowsHome: (): string => 'C:\\custom'
    }),
    'C:\\custom'
  )
})

test('Haneka owns a private runtime root and ignores the ambient Haneka home', (): void => {
  const env: NodeJS.ProcessEnv = { HERMES_HOME: '/home/test/.hermes' }
  const identity = { hasu: true, appNamePascal: 'HanekaAgent' }

  assert.equal(
    resolveProductHermesHome({
      home: '/home/test',
      appData: '/home/test/Library/Application Support',
      identity,
      env,
      platform: 'darwin'
    }),
    '/home/test/Library/Application Support/HanekaAgent/haneka-home'
  )

  assert.equal(
    resolveProductHermesHome({
      home: '/home/test',
      appData: '/home/test/Library/Application Support',
      identity,
      env: { ...env, HANEKA_HOME: '/private/haneka' },
      platform: 'darwin'
    }),
    '/private/haneka'
  )

  assert.throws(
    () =>
      resolveProductHermesHome({
        home: '/home/test',
        appData: '/home/test/Library/Application Support',
        identity,
        env: { HANEKA_HOME: '/home/test/.hermes/haneka' },
        platform: 'darwin'
      }),
    /Haneka data home must be separate from the shared Haneka home/
  )

  assert.equal(
    resolveProductHermesHome({
      home: 'C:\\Users\\test',
      appData: 'C:\\Users\\test\\AppData\\Roaming',
      identity,
      env,
      platform: 'win32'
    }),
    'C:\\Users\\test\\AppData\\Roaming\\HanekaAgent\\haneka-home'
  )
})

test.each(['hasu-home', 'hermes-home'])('legacy %s is renamed once into haneka-home', (legacy): void => {
  const calls: Array<[string, string]> = []
  const previous = `/ad/HanekaAgent/${legacy}`
  const exists = new Set([previous])

  const renamed = migrateLegacyPrivateHome({
    appData: '/ad',
    appNamePascal: 'HanekaAgent',
    existsSync: p => exists.has(p),
    renameSync: (from, to) => {
      calls.push([from, to])
      exists.delete(from)
      exists.add(to)
    }
  })

  assert.equal(renamed, '/ad/HanekaAgent/haneka-home')
  assert.deepEqual(calls, [[previous, '/ad/HanekaAgent/haneka-home']])

  // The canonical home wins even if an old directory reappears.
  exists.add(previous)
  assert.equal(
    migrateLegacyPrivateHome({
      appData: '/ad',
      appNamePascal: 'HanekaAgent',
      existsSync: p => exists.has(p),
      renameSync: (from, to) => calls.push([from, to])
    }),
    null
  )
  assert.equal(calls.length, 1)

  // A fresh install (no legacy dir) never renames.
  assert.equal(
    migrateLegacyPrivateHome({
      appData: '/fresh',
      appNamePascal: 'HanekaAgent',
      existsSync: () => false,
      renameSync: (from, to) => calls.push([from, to])
    }),
    null
  )
  assert.equal(calls.length, 1)
})

test('other desktop products keep the standard Haneka root resolution', (): void => {
  assert.equal(
    resolveProductHermesHome({
      home: '/home/test',
      appData: '/app-data',
      identity: { hasu: false, appNamePascal: 'Haneka' },
      env: { HERMES_HOME: '/explicit/hermes' },
      platform: 'linux'
    }),
    '/explicit/hermes'
  )
})

test('Haneka uses its canonical home and honors only its own override', () => {
  const identity = { hasu: true, appNamePascal: 'HanekaAgent', userDataDirectoryName: 'HanekaAgent' }
  const options = { home: '/Users/test', appData: '/Users/test/Library/Application Support', identity, platform: 'darwin' as const }
  assert.equal(resolveProductHermesHome({ ...options, env: { HANEKA_HOME: '/retired/hasu-home' } }), '/Users/test/Library/Application Support/HanekaAgent/haneka-home')
  assert.equal(resolveProductHermesHome({ ...options, env: { HANEKA_HOME: '/Users/test/haneka-home' } }), '/Users/test/haneka-home')
})
