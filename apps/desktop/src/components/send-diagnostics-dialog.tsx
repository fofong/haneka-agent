// Send Diagnostics — the consent-gated debug-bundle upload dialog.
//
// Rendered globally (wiring.tsx, beside ConfirmHost) and driven by the
// $sendDiagnostics store: any surface (the failed-turn error card today)
// opens it via requestSendDiagnostics(). Three faces:
//   consent   — privacy notice (what's collected, who can see it, retention)
//               with an explicit Upload button; nothing is sent before it.
//   uploading — spinner while the backend collects, redacts and uploads.
//   done      — the private view link (copyable) + where to pick up the
//               discussion: GitHub Issues · Nous Portal Support · Discord.
import { useStore } from '@nanostores/react'
import { useEffect, useState } from 'react'

import { Button } from '@/components/ui/button'
import { CopyButton } from '@/components/ui/copy-button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle
} from '@/components/ui/dialog'
import { useI18n } from '@/i18n'
import { ExternalLink as ExternalLinkAnchor, openExternalLink } from '@/lib/external-link'
import { ExternalLink, Loader2Icon, Lock } from '@/lib/icons'
import {
  $sendDiagnostics,
  confirmSendDiagnostics,
  dismissSendDiagnostics,
  type SendDiagnosticsResult,
  updateHanekaReportDraft
} from '@/store/send-diagnostics'

const SUPPORT_LINKS = [
  { key: 'github', url: 'https://github.com/NousResearch/hermes-agent/issues' },
  { key: 'portal', url: 'https://portal.nousresearch.com/help' },
  { key: 'discord', url: 'https://discord.gg/NousResearch' }
] as const

export function SendDiagnosticsHost() {
  const { locale, t } = useI18n()
  const hasuReport = window.hermesDesktop?.productVariant === 'hasu'
  const chinese = locale === 'zh' || locale === 'zh-hant'

  const copy = hasuReport
    ? {
        ...t.sendDiagnostics,
        title: chinese ? '向 Haneka Agent 提交问题' : 'Report a problem to Haneka Agent',
        privacyNotice: chinese
          ? '提交前请检查并编辑下面的内容。只会发送页面中显示的版本、系统、设置页面和问题描述；不会自动收集对话、日志、密钥或配置。服务会尝试脱敏常见密钥格式，请仔细检查文本后再提交。'
          : 'Review and edit the fields below before submitting. Only the displayed version, platform, settings page, report type, and issue text are sent; conversations, logs, keys, and configuration are not collected automatically. Common secret patterns are redacted server-side, but review the text before sending.',
        upload: chinese ? '提交报告' : 'Submit report',
        uploading: chinese ? '正在提交…' : 'Submitting…',
        doneTitle: chinese ? '报告已提交' : 'Report submitted',
        doneDescription: chinese ? '请保存报告编号，以便向 Haneka 支持人员查询。' : 'Keep this report ID so Haneka support can find your report.',
        failedHint: chinese ? '请检查网络连接后重试。' : 'Check your connection and try again.',
        handoffLead: ''
      }
    : t.sendDiagnostics

  const state = useStore($sendDiagnostics)
  const [clientDetails, setClientDetails] = useState('')
  const reportOpen = Boolean(state)
  const reportRoute = state?.route

  useEffect(() => {
    if (!hasuReport || !reportOpen || !window.hermesDesktop?.getVersion) {
      return
    }

    void window.hermesDesktop.getVersion().then(info => {
      setClientDetails(`${info.appVersion} · ${info.platform} · ${reportRoute || window.location.pathname}`)
    }).catch(() => setClientDetails(reportRoute || window.location.pathname))
  }, [hasuReport, reportOpen, reportRoute])

  if (!state || state.inline) {
    return null
  }

  const busy = state.phase === 'uploading'

  return (
    // Dismissal is allowed in EVERY phase, including mid-upload: the store's
    // generation guard makes a dismissed upload's completion a no-op, so Esc/
    // backdrop/Cancel are always an immediate way out (cancellation of the
    // in-flight request itself stays best-effort).
    <Dialog onOpenChange={open => (!open ? dismissSendDiagnostics() : undefined)} open>
      <DialogContent className="max-w-[30rem]">
        {state.phase === 'consent' || state.phase === 'uploading' ? (
          <>
            <DialogHeader>
              <DialogTitle className="flex items-center gap-2">
                <Lock className="size-4 text-(--ui-text-tertiary)" />
                {copy.title}
              </DialogTitle>
              <DialogDescription className="whitespace-pre-line text-left">{copy.privacyNotice}</DialogDescription>
            </DialogHeader>
            {hasuReport && (
              <div className="grid gap-3">
                <p className="text-xs text-(--ui-text-tertiary)">
                  {chinese ? '目标：' : 'Destination: '}https://hongyun.dev/hasu/api/v1/reports
                  <br />
                  {chinese ? '版本 / 系统 / 页面 / 类型：' : 'Version / platform / page / type: '}
                  {clientDetails || state.route} · {state.errorContext ? 'desktop_error' : 'user_report'}
                </p>
                <label className="grid gap-1 text-sm">
                  {chinese ? '发生了什么（必填）' : 'What happened? (required)'}
                  <textarea
                    className="min-h-20 rounded-md border border-(--ui-stroke-tertiary) bg-(--ui-surface-primary) p-2 text-sm"
                    maxLength={3000}
                    onChange={event => updateHanekaReportDraft('actual', event.target.value)}
                    value={state.actual ?? ''}
                  />
                </label>
                <label className="grid gap-1 text-sm">
                  {chinese ? '复现步骤（可选）' : 'Steps to reproduce (optional)'}
                  <textarea
                    className="min-h-16 rounded-md border border-(--ui-stroke-tertiary) bg-(--ui-surface-primary) p-2 text-sm"
                    maxLength={3000}
                    onChange={event => updateHanekaReportDraft('reproduction', event.target.value)}
                    value={state.reproduction ?? ''}
                  />
                </label>
                <label className="grid gap-1 text-sm">
                  {chinese ? '预期结果（可选）' : 'Expected result (optional)'}
                  <textarea
                    className="min-h-16 rounded-md border border-(--ui-stroke-tertiary) bg-(--ui-surface-primary) p-2 text-sm"
                    maxLength={3000}
                    onChange={event => updateHanekaReportDraft('expected', event.target.value)}
                    value={state.expected ?? ''}
                  />
                </label>
              </div>
            )}
            <DialogFooter>
              <Button onClick={dismissSendDiagnostics} variant="ghost">
                {copy.cancel}
              </Button>
              <Button
                disabled={busy || (hasuReport && !state.actual?.trim() && !state.reproduction?.trim())}
                onClick={() => void confirmSendDiagnostics()}
              >
                {busy ? (
                  <span className="flex items-center gap-1.5">
                    <Loader2Icon className="size-3.5 animate-spin" />
                    {copy.uploading}
                  </span>
                ) : (
                  copy.upload
                )}
              </Button>
            </DialogFooter>
          </>
        ) : state.phase === 'error' ? (
          <>
            <DialogHeader>
              <DialogTitle>{copy.failedTitle}</DialogTitle>
              <DialogDescription className="text-left">
                {state.error}
                {'\n'}
                {copy.failedHint}
              </DialogDescription>
            </DialogHeader>
            <DialogFooter>
              <Button onClick={dismissSendDiagnostics} variant="ghost">
                {copy.close}
              </Button>
            </DialogFooter>
          </>
        ) : (
          <>
            <DialogHeader>
              <DialogTitle>{copy.doneTitle}</DialogTitle>
              <DialogDescription className="text-left">{copy.doneDescription}</DialogDescription>
            </DialogHeader>
            {hasuReport ? (
              <p className="rounded-md border border-(--ui-stroke-tertiary) px-3 py-2 font-mono text-sm">
                {chinese ? '报告编号：' : 'Report ID: '}{state.result?.uploadId}
              </p>
            ) : (
              <>
                <DiagnosticsLinkRow result={state.result} />
                <div className="text-[0.8rem] text-(--ui-text-secondary)">{copy.handoffLead}</div>
                <div className="flex flex-wrap gap-1.5">
                  {SUPPORT_LINKS.map(link => (
                    <Button key={link.key} onClick={() => openExternalLink(link.url)} size="sm" variant="outline">
                      <ExternalLink className="size-3" />
                      {copy.links[link.key]}
                    </Button>
                  ))}
                </div>
              </>
            )}
            <DialogFooter>
              <Button onClick={dismissSendDiagnostics} variant="ghost">
                {copy.close}
              </Button>
            </DialogFooter>
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}

/** The uploaded bundle's private view link (copyable), or the upload id when
 *  the service returned no link. Shared by the modal and the update error box. */
export function DiagnosticsLinkRow({ result }: { result?: SendDiagnosticsResult }) {
  const { t } = useI18n()
  const copy = t.sendDiagnostics

  if (!result?.viewUrl && !result?.uploadId) {
    return null
  }

  return (
    <div
      className="flex min-w-0 items-center gap-2 rounded-md border border-(--ui-stroke-tertiary) px-3 py-2"
      data-selectable-text="true"
    >
      {result.viewUrl ? (
        // A real anchor, not a <code> span: right-click resolves the link
        // context menu (open / copy URL), left-click opens it, and the row's
        // data-selectable-text keeps drag-to-select working. `truncate` only
        // clips the paint — selection and copy still carry the full URL.
        // `native` because the in-app preview pane would open BEHIND a modal.
        <ExternalLinkAnchor
          className="min-w-0 flex-1 truncate font-mono text-[0.78rem] text-(--ui-text-secondary)"
          href={result.viewUrl}
          native
          title={result.viewUrl}
        >
          {result.viewUrl}
        </ExternalLinkAnchor>
      ) : (
        <code className="min-w-0 flex-1 truncate text-[0.78rem] text-(--ui-text-secondary)">
          {copy.uploadIdFallback(result.uploadId ?? '')}
        </code>
      )}
      <CopyButton
        appearance="inline"
        className="shrink-0"
        label={copy.copyLink}
        text={result.viewUrl ?? result.uploadId ?? ''}
      />
    </div>
  )
}
