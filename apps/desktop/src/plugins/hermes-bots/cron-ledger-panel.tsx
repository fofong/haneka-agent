import { hermesApi, useI18n } from '@hermes/plugin-sdk'
import { useEffect, useState } from 'react'

/** One missed-run ledger row from ``GET /api/cron/ledger`` (see
 *  ``hermes_cli/web_routers/cron_ledger.py``): a terminal ``missed ×N`` row
 *  whose error text carries the B3b resume hint. */
interface MissedRow {
  error: null | string
  finished_at: null | string
  id: string
  job_id: string
  scheduled_instant: null | string
}

/** One delivery receipt: an attempt whose ``delivery_outcome`` was settled. */
interface DeliveryRow {
  delivery_outcome: string
  finished_at: null | string
  id: string
  job_id: string
  status: string
}

interface CronLedger {
  deliveries: DeliveryRow[]
  deliveries_total: number
  missed: MissedRow[]
  missed_total: number
}

const _MAX_ROWS = 5

/**
 * Cron ledger blocks for the routines pane: the missed-run ledger (gaps the
 * scheduler booked, with their resume hints) and the delivery receipts (every
 * settled ``delivery_outcome``). Read-only — both blocks read the durable
 * executions ledger through the backend; a backend without the ledger answers
 * empty and the panel degrades to "nothing booked" instead of an error.
 */
export function CronLedgerPanel() {
  const { t } = useI18n()
  const c = t.cron
  const [ledger, setLedger] = useState<CronLedger | null>(null)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    let alive = true

    try {
      hermesApi<CronLedger>({ path: '/api/cron/ledger' })
        .then(value => {
          if (alive) {
            setLedger(value)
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
    <div className="mx-3 mt-2 grid gap-1.5 rounded-md border border-(--ui-stroke-secondary) px-2.5 py-2 text-[0.6875rem]">
      <div>
        <div className="text-[0.65rem] uppercase tracking-wider text-(--ui-text-quaternary)">
          {c.missedLedger}
          {ledger ? ` · ${ledger.missed_total}` : ''}
        </div>
        {failed ? (
          <div className="text-(--ui-text-tertiary)">{c.ledgerUnavailable}</div>
        ) : ledger === null ? (
          <div className="font-mono text-(--ui-text-tertiary)">…</div>
        ) : ledger.missed.length === 0 ? (
          <div className="text-(--ui-text-tertiary)">{c.ledgerEmpty}</div>
        ) : (
          ledger.missed.slice(0, _MAX_ROWS).map(row => (
            <div className="flex min-w-0 items-baseline gap-1.5" key={row.id}>
              <span className="shrink-0 font-mono text-(--ui-text-tertiary)">{row.finished_at ?? '—'}</span>
              <span className="shrink-0 font-mono">{row.job_id}</span>
              <span className="min-w-0 flex-1 truncate text-(--ui-text-tertiary)">{row.error ?? ''}</span>
            </div>
          ))
        )}
      </div>
      <div className="border-t border-(--ui-stroke-secondary) pt-1.5">
        <div className="text-[0.65rem] uppercase tracking-wider text-(--ui-text-quaternary)">
          {c.deliveryReceipts}
          {ledger ? ` · ${ledger.deliveries_total}` : ''}
        </div>
        {failed ? (
          <div className="text-(--ui-text-tertiary)">{c.ledgerUnavailable}</div>
        ) : ledger === null ? (
          <div className="font-mono text-(--ui-text-tertiary)">…</div>
        ) : ledger.deliveries.length === 0 ? (
          <div className="text-(--ui-text-tertiary)">{c.ledgerEmpty}</div>
        ) : (
          ledger.deliveries.slice(0, _MAX_ROWS).map(row => (
            <div className="flex min-w-0 items-baseline gap-1.5" key={row.id}>
              <span className="shrink-0 font-mono text-(--ui-text-tertiary)">{row.finished_at ?? '—'}</span>
              <span className="shrink-0 font-mono">{row.job_id}</span>
              <span className="shrink-0 font-mono">{row.delivery_outcome}</span>
            </div>
          ))
        )}
      </div>
    </div>
  )
}
