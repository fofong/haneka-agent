import { useEffect, useState } from 'react'

import { hermesApi } from '@/api/client'
import { useI18n } from '@/i18n'
import { ShieldLock } from '@/lib/icons'

import { SectionHeading } from './primitives'

/** One pending kernel approval from ``GET /api/approvals/inbox`` (see
 *  ``hermes_cli/web_routers/approvals_inbox.py``): a replay-safe snapshot of
 *  the gateway approval queue entry, already redacted by the kernel. */
interface ApprovalItem {
  command?: string
  description?: string
  pattern_key?: string
  request_id?: string
  session_key?: string
  surface?: string
}

interface ApprovalsInbox {
  items: ApprovalItem[]
  total: number
}

/**
 * Approval inbox card: the kernel's pending dangerous-command approvals across
 * every session (the gateway approval queue), shown as a read-only list —
 * there is no approve/deny HTTP endpoint upstream, so answering stays on the
 * channel that raised the prompt. A backend with an empty queue answers zero,
 * so the card degrades to "nothing pending" rather than an error.
 */
export function ApprovalsInboxCard() {
  const { t } = useI18n()
  const [inbox, setInbox] = useState<ApprovalsInbox | null>(null)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    let alive = true

    try {
      hermesApi<ApprovalsInbox>({ path: '/api/approvals/inbox' })
        .then(value => {
          if (alive) {
            setInbox(value)
          }
        })
        .catch(() => {
          if (alive) {
            setFailed(true)
          }
        })
    } catch {
      // No preload bridge (browser surface, test surface): the queue is unreachable.
      setFailed(true)
    }

    return () => {
      alive = false
    }
  }, [])

  return (
    <div className="mt-6">
      <SectionHeading icon={ShieldLock} title={t.settings.about.approvalsInbox} />
      <div className="rounded-xl border border-(--ui-stroke-tertiary) px-4 py-3">
        {failed ? (
          <p className="text-[length:var(--conversation-caption-font-size)] text-muted-foreground">
            {t.settings.about.approvalsInboxUnavailable}
          </p>
        ) : inbox === null ? (
          <p className="font-mono text-sm text-muted-foreground">…</p>
        ) : inbox.total === 0 ? (
          <p className="text-[length:var(--conversation-caption-font-size)] text-muted-foreground">
            {t.settings.about.approvalsInboxEmpty}
          </p>
        ) : (
          <div className="flex flex-col gap-1.5">
            <span className="font-mono text-sm text-foreground">
              {t.settings.about.approvalsInboxTotal(inbox.total)}
            </span>
            {inbox.items.map((item, index) => (
              <div
                className="flex flex-wrap items-baseline gap-2 text-xs"
                key={item.request_id ?? `${item.session_key}-${index}`}
              >
                <span className="font-mono text-[0.65rem] text-muted-foreground">{item.session_key ?? '—'}</span>
                <span className="min-w-0 flex-1 truncate font-mono text-[0.65rem] text-foreground">
                  {item.command ?? item.pattern_key ?? '—'}
                </span>
                {item.description ? (
                  <span className="w-full truncate text-muted-foreground">{item.description}</span>
                ) : null}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
