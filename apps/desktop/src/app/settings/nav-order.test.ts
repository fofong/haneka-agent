import { describe, expect, it } from 'vitest'

import { orderHaSuSettingsNav } from './nav-order'

describe('Haneka settings navigation order', () => {
  it('puts model setup first and keeps unknown contributed pages in their relative order', () => {
    const groups = [
      { id: 'plugins' },
      { id: 'config:appearance' },
      { id: 'extension:one' },
      { id: 'providers' },
      { id: 'messaging' },
      { id: 'capabilities' },
      { id: 'config:model' },
      { id: 'extension:two' }
    ]

    expect(orderHaSuSettingsNav(groups).map(group => group.id)).toEqual([
      'config:model',
      'providers',
      'capabilities',
      'messaging',
      'config:appearance',
      'plugins',
      'extension:one',
      'extension:two'
    ])
  })
})
