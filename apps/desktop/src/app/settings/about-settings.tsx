import { useStore } from '@nanostores/react'
import { type ReactElement, useEffect } from 'react'

import { Button } from '@/components/ui/button'
import { UpdateStatusCard, VersionHero } from '@/components/update-status'
import { VersionDetails } from '@/components/version-details'
import { useI18n } from '@/i18n'
import { RefreshCw } from '@/lib/icons'
import { $cloudOwnsUpdates } from '@/store/cloud-updates'
import { requestSendDiagnostics } from '@/store/send-diagnostics'
import { $connection } from '@/store/session'
import { $desktopVersion, checkBackendUpdates, refreshDesktopVersion } from '@/store/updates'

import { ApprovalsInboxCard } from './approvals-inbox-card'
import { EffectLedgerCard } from './effect-ledger-card'
import { SectionHeading, SettingsContent } from './primitives'
import { RecoveryTimelineCard } from './recovery-timeline-card'
import { SETTING_IDS, settingElementId } from './settings-manifest'
import { UninstallSection } from './uninstall-section'
import { UpdateChannelRow } from './update-channel-row'
import { useSettingDeepLink } from './use-setting-deep-link'

interface AboutSettingsProps {
  subpage?: string
}

export function AboutSettings({ subpage }: AboutSettingsProps = {}): ReactElement {
  useSettingDeepLink('about', page => subpage === undefined || page === subpage)

  if (subpage === 'uninstall') {
    return (
      <SettingsContent>
        <UninstallSection />
      </SettingsContent>
    )
  }

  return <AppUpdatesSettings includeUninstall={subpage === undefined} />
}

interface AppUpdatesSettingsProps {
  includeUninstall: boolean
}

function AppUpdatesSettings({ includeUninstall }: AppUpdatesSettingsProps): ReactElement {
  const { locale, t } = useI18n()
  const version = useStore($desktopVersion)
  const connection = useStore($connection)
  const remote = connection?.mode === 'remote'
  const hasuBuild = typeof window !== 'undefined' && window.hermesDesktop?.productVariant === 'hasu'
  const chinese = locale === 'zh' || locale === 'zh-hant'
  // Haneka Agent Cloud updates its agents itself: no checker, channel or Update button for what it owns.
  const cloudOwned = useStore($cloudOwnsUpdates)
  const showBackend = remote && !cloudOwned.backend

  // Refresh the running version when About opens or the active gateway changes.
  useEffect((): void => {
    void refreshDesktopVersion()

    if (showBackend) {
      void checkBackendUpdates()
    }
  }, [connection, showBackend])

  return (
    <SettingsContent>
      <VersionHero version={version} />
      <div className="mx-auto mt-4 w-full max-w-2xl">
        {!cloudOwned.client && !hasuBuild && (
          <>
            <SectionHeading icon={RefreshCw} title={t.settings.about.updates} />
            <div className="grid gap-3" id={settingElementId(SETTING_IDS.about.updates)}>
              <UpdateStatusCard target="client" version={version} />
              <UpdateChannelRow />
              {/* Client and remote backend updates are independent. Only the client has release notes. */}
              {showBackend && <UpdateStatusCard showReleaseNotes={false} target="backend" version={version} />}
            </div>
          </>
        )}
        {hasuBuild && (
          <div className="mx-auto mt-4 w-full max-w-2xl rounded-lg border border-(--ui-stroke-tertiary) p-4">
            <SectionHeading icon={RefreshCw} title={chinese ? 'Haneka Agent 更新' : 'Haneka Agent updates'} />
            <p className="text-sm text-(--ui-text-secondary)">
              {chinese
                ? 'Haneka 专属签名更新服务尚未配置。此版本不会检查或安装上游更新。'
                : 'Haneka signed updates are not configured yet. This build will not check for or install upstream updates.'}
            </p>
          </div>
        )}
        {hasuBuild && (
          <div className="mx-auto mt-4 w-full max-w-2xl rounded-lg border border-(--ui-stroke-tertiary) p-4">
            <SectionHeading icon={RefreshCw} title={chinese ? '反馈问题' : 'Report a problem'} />
            <p className="mb-3 text-sm text-(--ui-text-secondary)">
              {chinese ? '检查并编辑将提交的内容；不会自动附加日志或对话。' : 'Review and edit the report before sending. Logs and conversations are never attached automatically.'}
            </p>
            <Button onClick={() => requestSendDiagnostics()} size="sm" variant="outline">
              {chinese ? '提交问题报告' : 'Submit a bug report'}
            </Button>
          </div>
        )}
        {version && <VersionDetails version={version} />}
        <EffectLedgerCard />
        <RecoveryTimelineCard />
        <ApprovalsInboxCard />
        {includeUninstall && <UninstallSection />}
      </div>
    </SettingsContent>
  )
}
