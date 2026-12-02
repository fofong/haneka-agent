import { describe, expect, it } from 'vitest'

import { hanekaNavigationLabel } from './product-copy'

describe('Haneka navigation labels', () => {
  it('uses localized task-oriented language for bundled locales', () => {
    expect(hanekaNavigationLabel('zh', 'newTask', 'New session')).toBe('新建任务')
    expect(hanekaNavigationLabel('en', 'tasks', 'Sessions')).toBe('Tasks')
  })

  it('falls back to English for registered locales without a product override', () => {
    expect(hanekaNavigationLabel('pl', 'tasks', 'Sesje')).toBe('Tasks')
  })
})
