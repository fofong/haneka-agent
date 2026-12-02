import { useEffect, useState } from 'react'

import { hermesApi } from '@/api/client'
import { useI18n } from '@/i18n'
import { Activity } from '@/lib/icons'

import { SectionHeading } from './primitives'

/** The read-only shape of ``GET /api/effect-ledger/stats`` (see
 *  ``hermes_cli/web_routers/effect_ledger.py``). ``recent_20`` is fetched by
 *  the endpoint for future use; this card renders totals only. */
interface EffectLedgerStats {
  by_status: Record<string, number>
  recent_20: unknown[]
  total: number
}

/**
 * Minimal effect-ledger card: total bookings and the per-state breakdown of
 * the durable side-effect ledger (intent → executing → confirmed / uncertain
 * / paused). Read-only by design — the ledger is reconciled by the backend,
 * never from the UI. A backend without the ledger answers zeros, so the card
 * degrades to an empty ledger rather than an error.
 */
export function EffectLedgerCard() {
  const { t } = useI18n()
  const [stats, setStats] = useState<EffectLedgerStats | null>(null)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    let alive = true

    try {
      hermesApi<EffectLedgerStats>({ path: '/api/effect-ledger/stats' })
        .then(value => {
          if (alive) {
            setStats(value)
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
      <SectionHeading icon={Activity} title={t.settings.about.effectLedger} />
      <div className="rounded-xl border border-(--ui-stroke-tertiary) px-4 py-3">
        {failed ? (
          <p className="text-[length:var(--conversation-caption-font-size)] text-muted-foreground">
            {t.settings.about.effectLedgerUnavailable}
          </p>
        ) : stats === null ? (
          <p className="font-mono text-sm text-muted-foreground">…</p>
        ) : (
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-sm text-foreground">{t.settings.about.effectLedgerTotal(stats.total)}</span>
            {Object.entries(stats.by_status).map(([status, count]) => (
              <span key={status} className="rounded-md bg-background px-2.5 py-1 font-mono text-xs text-foreground">
                {status} · {count}
              </span>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
