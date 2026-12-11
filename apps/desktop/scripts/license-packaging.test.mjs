import { existsSync } from 'node:fs'
import { createRequire } from 'node:module'
import path from 'node:path'
import { expect, it } from 'vitest'

const require = createRequire(import.meta.url)
const desktopRoot = path.resolve(import.meta.dirname, '..')
const builderConfig = require(path.join(desktopRoot, 'electron-builder.config.cjs'))

it('keeps Haneka and upstream license notices in packaged desktop resources', () => {
  for (const name of ['LICENSE', 'NOTICE', 'THIRD_PARTY_LICENSES.md']) {
    expect(builderConfig.extraResources).toContainEqual({
      from: `../../${name}`,
      to: name
    })
    expect(existsSync(path.resolve(desktopRoot, `../../${name}`))).toBe(true)
  }
})

