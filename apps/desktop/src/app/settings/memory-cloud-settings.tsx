// Settings ▸ Memory: the user's own control surface for local-memory cloud
// sync (MemoraX local tiers → iCloud Drive / Google Drive). The vendor cloud
// stays disabled by policy. iCloud sign-in is OS-level (Apple ID in System
// Settings — this page only checks and deep-links); Google Drive sign-in is
// rclone OAuth against the user's OWN OAuth client, with the consent page
// opening in the user's own browser. The app stores no Google password and
// sees no auth code; rclone owns the token in ~/.rclone.conf.
import { useCallback, useEffect, useState } from 'react'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { useI18n } from '@/i18n'
import { Archive, Brain, BrandApple, BrandGoogle, ExternalLink, RefreshCw } from '@/lib/icons'

import { ListRow, SectionHeading, SettingsContent, ToggleRow } from './primitives'

interface MemoryCloudSource {
  exists: boolean
  file_count: number
  name: string
  path: string
}

interface MemoryCloudProviderState {
  destination?: string
  effective_mode?: string
  enabled: boolean
  hint?: string
  ready: boolean
}

interface MemoryCloudStatus {
  config_path: string
  log_tail: string[]
  providers: Record<MemoryCloudProviderId, MemoryCloudProviderState>
  sources: MemoryCloudSource[]
}

interface AppleAuthState {
  path?: string
  ready?: boolean
}

interface GdriveAuthState {
  authorized?: boolean
  installed?: boolean
  remoteExists?: boolean
}

type MemoryCloudProviderId = 'gdrive' | 'icloud'

const PROVIDER_IDS: readonly MemoryCloudProviderId[] = ['icloud', 'gdrive']

const PROVIDER_LABELS: Record<MemoryCloudProviderId, string> = {
  gdrive: 'Google Drive',
  icloud: 'iCloud Drive'
}

const GOOGLE_CONSOLE_URL = 'https://console.cloud.google.com/apis/credentials'

const CAPTION = 'text-[length:var(--conversation-caption-font-size)] leading-(--conversation-caption-line-height)'

export function MemoryCloudSettings() {
  const { t } = useI18n()
  const copy = t.settings.memoryCloud
  const api = window.hermesDesktop?.memoryCloud
  const [status, setStatus] = useState<MemoryCloudStatus | null>(null)
  const [apple, setApple] = useState<AppleAuthState | null>(null)
  const [gdriveAuth, setGdriveAuth] = useState<GdriveAuthState | null>(null)
  const [error, setError] = useState<null | string>(null)
  const [busy, setBusy] = useState<null | string>(null)
  const [result, setResult] = useState<null | string>(null)
  const [clientId, setClientId] = useState('')
  const [clientKey, setClientKey] = useState('')

  const refresh = useCallback(async () => {
    if (!api) {
      setError(copy.cliMissing)

      return
    }

    const response = await api.status()

    if (response.error) {
      setError(response.error)
      setStatus(null)
    } else {
      setError(null)
      setStatus((response.status ?? null) as MemoryCloudStatus | null)
    }

    // Login-state probes are best-effort: a failure here must not hide the
    // sync status that already loaded.
    const gdrive = await api.gdriveAuthStatus()

    setGdriveAuth((gdrive.status ?? null) as GdriveAuthState | null)

    const appleState = await api.appleStatus()

    setApple((appleState.status ?? null) as AppleAuthState | null)
  }, [api, copy])

  useEffect(() => {
    void refresh()
  }, [refresh])

  const toggleProvider = async (provider: MemoryCloudProviderId, on: boolean) => {
    if (!api || busy) {
      return
    }

    setBusy(`${provider}:toggle`)

    try {
      const response = await api.setProviderEnabled(provider, on)

      if (response.error) {
        setResult(`${PROVIDER_LABELS[provider]}: ${response.error}`)
      }

      await refresh()
    } finally {
      setBusy(null)
    }
  }

  const syncProvider = async (provider: MemoryCloudProviderId) => {
    if (!api || busy) {
      return
    }

    setBusy(`${provider}:sync`)
    setResult(null)

    try {
      const response = await api.sync(provider)

      setResult(response.ok ? (response.output ?? copy.syncDone) : `${PROVIDER_LABELS[provider]}: ${response.error}`)
      await refresh()
    } finally {
      setBusy(null)
    }
  }

  const openAppleSettings = async () => {
    if (!api || busy) {
      return
    }

    setBusy('icloud:apple')
    setResult(null)

    try {
      const response = await api.appleOpenSettings()

      if (response.error) {
        setResult(`${PROVIDER_LABELS.icloud}: ${response.error}`)
      }
    } finally {
      setBusy(null)
    }
  }

  const saveGdriveClient = async () => {
    if (!api || busy) {
      return
    }

    setBusy('gdrive:setup')
    setResult(null)

    try {
      const response = await api.gdriveSetup(clientId.trim(), clientKey.trim())

      if (response.error) {
        setResult(`Google Drive: ${response.error}`)
      } else {
        setResult(copy.gdriveSaved)
        setClientId('')
        setClientKey('')
      }

      await refresh()
    } finally {
      setBusy(null)
    }
  }

  const connectGdrive = async () => {
    if (!api || busy) {
      return
    }

    setBusy('gdrive:connect')
    setResult(null)

    try {
      const response = await api.gdriveConnect()

      if (response.error) {
        setResult(`Google Drive: ${response.error}`)
      } else {
        setResult(copy.gdriveAuthorized)
      }

      await refresh()
    } finally {
      setBusy(null)
    }
  }

  const gdriveStateLine = (state: MemoryCloudProviderState | undefined) => {
    const parts = [
      state ? (state.ready ? copy.ready : copy.notReady) : '',
      state?.destination,
      state?.effective_mode ? `mode: ${state.effective_mode}` : ''
    ]

    if (gdriveAuth?.authorized) {
      parts.push(copy.gdriveAuthorized)
    } else if (gdriveAuth?.remoteExists) {
      parts.push(copy.gdriveNotAuthorized)
    }

    return parts.filter(Boolean).join(' · ')
  }

  return (
    <SettingsContent>
      <SectionHeading icon={Brain} page title={t.settings.nav.memoryCloud} />

      <p className={`${CAPTION} mb-4 text-(--ui-text-tertiary)`}>{copy.intro}</p>

      {error && (
        <p className={`${CAPTION} mb-4 text-destructive`} role="alert">
          {error}
        </p>
      )}

      {result && (
        <p className={`${CAPTION} mb-4 text-(--ui-text-tertiary)`} role="status">
          {result}
        </p>
      )}

      <SectionHeading
        aside={
          <Button disabled={busy !== null} onClick={() => void refresh()} size="sm" type="button" variant="ghost">
            <RefreshCw className="size-3.5" />
            {copy.refresh}
          </Button>
        }
        icon={Archive}
        title={copy.sources}
      />
      {status?.sources.map(source => (
        <ListRow
          description={`${source.path} · ${source.exists ? copy.files(source.file_count) : copy.missing}`}
          key={source.name}
          title={source.name}
        />
      ))}

      <SectionHeading icon={Brain} title={copy.providers} />
      {PROVIDER_IDS.map(provider => {
        const state = status?.providers?.[provider]

        return (
          <ToggleRow
            below={
              provider === 'icloud' ? (
                <div className="mt-2 flex flex-col gap-2">
                  <div className="flex items-center gap-2">
                    <Button
                      disabled={busy !== null}
                      onClick={() => void syncProvider(provider)}
                      size="sm"
                      type="button"
                      variant="outline"
                    >
                      {busy === `${provider}:sync` ? copy.syncing : copy.syncNow}
                    </Button>
                    <Button
                      disabled={busy !== null}
                      onClick={() => void openAppleSettings()}
                      size="sm"
                      type="button"
                      variant="ghost"
                    >
                      <BrandApple className="size-3.5" />
                      {copy.appleLogin}
                    </Button>
                  </div>
                  {apple && !apple.ready && <p className={`${CAPTION} text-(--ui-text-tertiary)`}>{copy.appleHint}</p>}
                </div>
              ) : (
                <div className="mt-2 flex flex-col gap-2">
                  <div className="flex items-center gap-2">
                    <Button
                      disabled={busy !== null}
                      onClick={() => void syncProvider(provider)}
                      size="sm"
                      type="button"
                      variant="outline"
                    >
                      {busy === `${provider}:sync` ? copy.syncing : copy.syncNow}
                    </Button>
                    {gdriveAuth?.remoteExists && !gdriveAuth.authorized && (
                      <Button
                        disabled={busy !== null}
                        onClick={() => void connectGdrive()}
                        size="sm"
                        type="button"
                        variant="outline"
                      >
                        <BrandGoogle className="size-3.5" />
                        {busy === 'gdrive:connect' ? copy.gdriveConnecting : copy.gdriveConnect}
                      </Button>
                    )}
                  </div>
                  {gdriveAuth && !gdriveAuth.installed && (
                    <p className={`${CAPTION} text-(--ui-text-tertiary)`}>{copy.gdriveNotInstalled}</p>
                  )}
                  {gdriveAuth?.installed && !gdriveAuth.remoteExists && (
                    <div className="border-(--border) bg-(--ui-chat-surface-background) flex flex-col gap-2 rounded-md border p-3">
                      <p className={`${CAPTION} text-(--ui-text-tertiary)`}>{copy.gdriveSetupHint}</p>
                      <Input
                        autoComplete="off"
                        onChange={event => setClientId(event.target.value)}
                        placeholder={copy.gdriveClientId}
                        spellCheck={false}
                        value={clientId}
                      />
                      <Input
                        autoComplete="off"
                        onChange={event => setClientKey(event.target.value)}
                        placeholder={copy.gdriveClientKey}
                        spellCheck={false}
                        type="password"
                        value={clientKey}
                      />
                      <div className="flex items-center gap-2">
                        <Button
                          disabled={busy !== null || !clientId.trim() || !clientKey.trim()}
                          onClick={() => void saveGdriveClient()}
                          size="sm"
                          type="button"
                        >
                          {busy === 'gdrive:setup' ? copy.gdriveSaving : copy.gdriveSave}
                        </Button>
                        <Button
                          onClick={() => void window.hermesDesktop?.openExternal(GOOGLE_CONSOLE_URL)}
                          size="sm"
                          type="button"
                          variant="ghost"
                        >
                          <ExternalLink className="size-3.5" />
                          {copy.gdriveGuide}
                        </Button>
                      </div>
                    </div>
                  )}
                </div>
              )
            }
            checked={state?.enabled ?? false}
            description={
              provider === 'gdrive'
                ? gdriveStateLine(state) || undefined
                : state
                  ? [
                      state.ready ? copy.ready : copy.notReady,
                      state.destination,
                      state.effective_mode ? `mode: ${state.effective_mode}` : ''
                    ]
                      .filter(Boolean)
                      .join(' · ')
                  : undefined
            }
            disabled={!api || busy !== null}
            hint={state?.hint}
            key={provider}
            label={PROVIDER_LABELS[provider]}
            onChange={on => void toggleProvider(provider, on)}
          />
        )
      })}

      {(status?.log_tail?.length ?? 0) > 0 && (
        <>
          <SectionHeading icon={Archive} title={copy.lastLog} />
          <pre className="bg-(--ui-chat-surface-background) mt-1 overflow-x-auto rounded-md p-3 font-mono text-[0.68rem] leading-relaxed whitespace-pre-wrap text-(--ui-text-tertiary)">
            {status?.log_tail.join('\n')}
          </pre>
        </>
      )}
    </SettingsContent>
  )
}
