import { useEffect, useState } from 'react'

import { hermesApi } from '@/api/client'
import { useI18n } from '@/i18n'
import { RefreshCw } from '@/lib/icons'

import { SectionHeading } from './primitives'

/** One merged timeline event from ``GET /api/recovery/timeline`` (see
 *  ``hermes_cli/web_routers/recovery_timeline.py``): ``missed`` (a gap the
 *  scheduler booked, error text carries the resume hint), ``recovery`` (an
 *  owner proved gone), ``handoff`` (a retry in flight), ``incident`` (a cron
 *  failure incident). */
interface RecoveryEvent {
  at: null | string
  detail: null | string
  job_id: string
  kind: string
  lease_fence: null | number
  status: string
}

interface RecoveryLease {
  acquired_at: null | string
  expires_at: null | string
  fence: number
  job_id: string
  live: boolean
  owner: string
}

interface RecoveryTimeline {
  events: RecoveryEvent[]
  leases: RecoveryLease[]
  totals: { events: number; leases: number }
}

/**
 * Recovery timeline card: the merged, time-descending view of recovery / retry
 * / lease events from the cron ledgers (missed runs with their resume hints,
 * proved-dead owners, open handoffs, failure incidents) plus the current
 * job-lease holders. Read-only by design — recovery is orchestrated by the
 * backend, never from the UI. A backend without the ledgers answers empty, so
 * the card degrades to "nothing booked" rather than an error.
 */
export function RecoveryTimelineCard() {
  const { t } = useI18n()
  const [timeline, setTimeline] = useState<RecoveryTimeline | null>(null)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    let alive = true

    try {
      hermesApi<RecoveryTimeline>({ path: '/api/recovery/timeline' })
        .then(value => {
          if (alive) {
            setTimeline(value)
          }
        })
        .catch(() => {
          if (alive) {
            setFailed(true)
          }
        })
    } catch {
      // No preload bridge (browser surface, test surface): the ledger is unreachable.
      setFailed(true)
    }

    return () => {
      alive = false
    }
  }, [])

  return (
    <div className="mt-6">
      <SectionHeading icon={RefreshCw} title={t.settings.about.recoveryTimeline} />
      <div className="rounded-xl border border-(--ui-stroke-tertiary) px-4 py-3">
        {failed ? (
          <p className="text-[length:var(--conversation-caption-font-size)] text-muted-foreground">
            {t.settings.about.recoveryTimelineUnavailable}
          </p>
        ) : timeline === null ? (
          <p className="font-mono text-sm text-muted-foreground">…</p>
        ) : timeline.events.length === 0 && timeline.leases.length === 0 ? (
          <p className="text-[length:var(--conversation-caption-font-size)] text-muted-foreground">
            {t.settings.about.recoveryTimelineEmpty}
          </p>
        ) : (
          <div className="flex flex-col gap-1.5">
            {timeline.events.map((event, index) => (
              <div
                className="flex flex-wrap items-baseline gap-2 text-xs"
                // Events carry no stable unique id across sources; position is the render key.
                key={`${event.kind}-${event.job_id}-${event.at}-${index}`}
              >
                <span className="rounded-md bg-background px-2 py-0.5 font-mono text-[0.65rem] text-foreground">
                  {event.kind}
                </span>
                <span className="font-mono text-[0.65rem] text-muted-foreground">{event.at ?? '—'}</span>
                <span className="font-mono text-[0.65rem] text-foreground">{event.job_id}</span>
                {event.detail ? (
                  <span className="min-w-0 flex-1 truncate text-muted-foreground">{event.detail}</span>
                ) : null}
              </div>
            ))}
            {timeline.leases.map(lease => (
              <div className="flex flex-wrap items-baseline gap-2 text-xs" key={`lease-${lease.job_id}`}>
                <span className="rounded-md bg-background px-2 py-0.5 font-mono text-[0.65rem] text-foreground">
                  lease{lease.live ? '' : ' · expired'}
                </span>
                <span className="font-mono text-[0.65rem] text-foreground">{lease.job_id}</span>
                <span className="font-mono text-[0.65rem] text-muted-foreground">
                  {lease.owner} · fence {lease.fence}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
