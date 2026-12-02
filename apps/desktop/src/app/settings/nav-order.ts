const HASU_SETTINGS_ORDER = [
  'config:model',
  'providers',
  'gateway',
  'web-access',
  'capabilities',
  'messaging',
  'config:workspace',
  'config:advanced',
  'config:safety',
  'keys',
  'config:browser',
  'vault',
  'config:memory',
  'memory-cloud',
  'config:voice',
  'config:chat',
  'config:appearance',
  'notifications',
  'keybinds',
  'sessions',
  'plugins',
  'about'
] as const

export function orderHaSuSettingsNav<T extends { id: string }>(groups: readonly T[]): T[] {
  const priority = new Map<string, number>(HASU_SETTINGS_ORDER.map((id, index) => [id, index]))

  return groups
    .map((group, index) => ({ group, index, priority: priority.get(group.id) ?? Number.MAX_SAFE_INTEGER }))
    .sort((left, right) => left.priority - right.priority || left.index - right.index)
    .map(({ group }) => group)
}
