import { useStore } from '@nanostores/react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import { useGatewayRequest } from '@/app/gateway/hooks/use-gateway-request'
import { translateNow } from '@/i18n'
import { persistString, storedString } from '@/lib/storage'
import { $gatewayState } from '@/store/session'

// In-window floating proactive-task board, patterned after the floating pet:
// a draggable mini card (default: top-right corner) showing the next scheduled
// cron job with a live countdown; clicking expands the full job list where
// each row can fire its job immediately via `cron.manage` action=run.
//
// Position and the mini/dot preference persist in localStorage (same choke
// point as the pet). Data comes from the gateway's cron store, polled on
// gateway-open / window-focus / a slow visible-only interval.

const POSITION_KEY = 'hermes.desktop.taskboard-position.v1'
const MODE_KEY = 'hermes.desktop.taskboard-mode.v1'
const MINI_W = 300
const EXPANDED_W = 340
const NOMINAL_H = 150
const POLL_MS = 60_000

interface CronJobRow {
  job_id: string
  name?: string
  prompt_preview?: string
  script?: string | null
  next_run_at?: string | null
  last_run_at?: string | null
  last_status?: string | null
  enabled?: boolean
  state?: string | null
}

interface Point {
  x: number
  y: number
}

type Mode = 'dot' | 'expanded' | 'mini'

// Keep a w×h box fully inside the viewport (same contract as the pet).
function clampPoint(x: number, y: number, w: number, h: number): Point {
  return {
    x: Math.min(Math.max(0, x), Math.max(0, (window.innerWidth || 800) - w)),
    y: Math.min(Math.max(0, y), Math.max(0, (window.innerHeight || 600) - h))
  }
}

function loadPosition(): Point {
  try {
    const raw = storedString(POSITION_KEY)

    if (raw) {
      const parsed = JSON.parse(raw) as Point

      if (typeof parsed.x === 'number' && typeof parsed.y === 'number') {
        return clampPoint(parsed.x, parsed.y, MINI_W, NOMINAL_H)
      }
    }
  } catch {
    // fall through to default
  }

  // Default: top-right corner.
  return clampPoint((window.innerWidth || 800) - MINI_W - 16, 16, MINI_W, NOMINAL_H)
}

function loadMode(): Mode {
  return storedString(MODE_KEY) === 'dot' ? 'dot' : 'mini'
}

function parseTime(value?: string | null): Date | null {
  if (!value) {
    return null
  }

  const date = new Date(value)

  return Number.isNaN(date.getTime()) ? null : date
}

// Locale-neutral compact countdown: "3d5h" / "2h49m" / "49m" / "⚡" (due).
function shortCountdown(target: Date, now: number): string {
  const ms = target.getTime() - now

  if (ms <= 0) {
    return '⚡'
  }

  const s = Math.floor(ms / 1000)
  const d = Math.floor(s / 86400)
  const h = Math.floor((s % 86400) / 3600)
  const m = Math.floor((s % 3600) / 60)

  if (d > 0) {
    return `${d}d${h}h`
  }

  return h > 0 ? `${h}h${m}m` : m > 0 ? `${m}m` : `${Math.ceil(ms / 1000)}s`
}

function fmtTime(d: Date): string {
  const p = (n: number) => String(n).padStart(2, '0')

  return `${d.getMonth() + 1}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

function isRunnable(job: CronJobRow): boolean {
  return job.enabled !== false && job.state !== 'paused' && job.state !== 'completed'
}

export function FloatingTaskBoard() {
  const { requestGateway } = useGatewayRequest()
  const gatewayState = useStore($gatewayState)

  const [mode, setMode] = useState<Mode>(loadMode)
  const [position, setPosition] = useState<Point>(loadPosition)
  const [jobs, setJobs] = useState<CronJobRow[] | null>(null)
  const [failed, setFailed] = useState(false)
  const [runningIds, setRunningIds] = useState<ReadonlySet<string>>(() => new Set())
  const [runError, setRunError] = useState<{ jobId: string; message: string } | null>(null)
  const [now, setNow] = useState(() => Date.now())

  const containerRef = useRef<HTMLDivElement | null>(null)
  // Live drag bookkeeping: origin offset + moved flag + last committed point,
  // so the release commit never reads a stale render closure.
  const dragRef = useRef<{ dx: number; dy: number; moved: boolean; x: number; y: number } | null>(null)

  const refresh = useCallback(async () => {
    try {
      const data = await requestGateway<{ jobs?: CronJobRow[] }>('cron.manage', {
        action: 'list',
        include_disabled: true
      })

      setJobs(Array.isArray(data?.jobs) ? data.jobs : [])
      setFailed(false)
    } catch {
      // Keep the last good list; the card shows a retry affordance instead.
      setFailed(true)
    }
  }, [requestGateway])

  // Load when the gateway opens, on every window focus, and on a slow poll
  // while the window is visible (same contract family as the pet's backstop).
  useEffect(() => {
    if (gatewayState !== 'open') {
      return
    }

    void refresh()

    const pull = () => {
      if (document.visibilityState === 'visible') {
        void refresh()
      }
    }

    window.addEventListener('focus', pull)
    const timer = window.setInterval(pull, POLL_MS)

    return () => {
      window.removeEventListener('focus', pull)
      window.clearInterval(timer)
    }
  }, [gatewayState, refresh])

  // Countdown tick — only the collapsed forms render a live countdown.
  useEffect(() => {
    if (mode === 'expanded') {
      return
    }

    const timer = window.setInterval(() => setNow(Date.now()), 1000)

    return () => window.clearInterval(timer)
  }, [mode])

  // Never let a shrunk window strand the card.
  useEffect(() => {
    const reclamp = () =>
      setPosition(prev => {
        const next = clampPoint(prev.x, prev.y, MINI_W, NOMINAL_H)

        return next.x === prev.x && next.y === prev.y ? prev : next
      })

    window.addEventListener('resize', reclamp)

    return () => window.removeEventListener('resize', reclamp)
  }, [])

  const commitMode = useCallback((next: Mode) => {
    setMode(next)
    // 'expanded' is transient; only mini/dot survive a restart.
    persistString(MODE_KEY, next === 'dot' ? 'dot' : 'mini')
  }, [])

  const runJob = useCallback(
    async (jobId: string) => {
      setRunningIds(prev => new Set(prev).add(jobId))
      setRunError(null)

      try {
        const result = await requestGateway<{ success?: boolean; error?: string }>('cron.manage', {
          action: 'run',
          name: jobId
        })

        if (!result?.success) {
          throw new Error(result?.error || translateNow('cron.lastRunFailed'))
        }

        await refresh()
      } catch (error) {
        setRunError({ jobId, message: error instanceof Error ? error.message : translateNow('cron.lastRunFailed') })
      } finally {
        setRunningIds(prev => {
          const next = new Set(prev)
          next.delete(jobId)

          return next
        })
      }
    },
    [refresh, requestGateway]
  )

  // Drag follows the pet's pattern: state commits per move (the card is a
  // small tree, and keeping React's style authoritative means the countdown
  // tick can never reset a mid-drag offset); persistence happens on release.
  const onPointerDown = useCallback((e: React.PointerEvent) => {
    const el = containerRef.current

    if (!el || e.button !== 0 || (e.target as Element).closest('[data-no-drag]')) {
      return
    }

    const rect = el.getBoundingClientRect()

    dragRef.current = { dx: e.clientX - rect.left, dy: e.clientY - rect.top, moved: false, x: rect.left, y: rect.top }
    el.setPointerCapture(e.pointerId)
  }, [])

  const onPointerMove = useCallback((e: React.PointerEvent) => {
    const drag = dragRef.current
    const el = containerRef.current

    if (!drag || !el) {
      return
    }

    const next = clampPoint(e.clientX - drag.dx, e.clientY - drag.dy, el.offsetWidth, el.offsetHeight)

    if (!drag.moved && Math.abs(next.x - drag.x) + Math.abs(next.y - drag.y) < 4) {
      return
    }

    drag.moved = true
    drag.x = next.x
    drag.y = next.y
    setPosition(next)
  }, [])

  const onPointerUp = useCallback(
    (e: React.PointerEvent) => {
      const drag = dragRef.current

      dragRef.current = null
      const el = containerRef.current

      if (el?.hasPointerCapture?.(e.pointerId)) {
        el.releasePointerCapture(e.pointerId)
      }

      if (!drag) {
        return
      }

      if (drag.moved) {
        persistString(POSITION_KEY, JSON.stringify({ x: drag.x, y: drag.y }))

        return
      }

      // A click (no drag) promotes the card one step: dot → mini → expanded.
      if (mode === 'dot') {
        commitMode('mini')
      } else if (mode === 'mini') {
        setMode('expanded')
      }
    },
    [commitMode, mode]
  )

  const { upcoming, others } = useMemo(() => {
    const withNext: Array<{ job: CronJobRow; next: Date }> = []
    const rest: CronJobRow[] = []

    for (const job of jobs ?? []) {
      const next = parseTime(job.next_run_at)

      if (isRunnable(job) && next) {
        withNext.push({ job, next })
      } else {
        rest.push(job)
      }
    }

    withNext.sort((a, b) => a.next.getTime() - b.next.getTime())

    return { others: rest, upcoming: withNext }
  }, [jobs])

  const dragHandlers = {
    onPointerCancel: () => {
      dragRef.current = null
    },
    onPointerDown,
    onPointerMove,
    onPointerUp
  }

  const width = mode === 'expanded' ? EXPANDED_W : MINI_W
  const top = `min(${position.y}px, max(0px, 100dvh - ${NOMINAL_H}px))`

  const shellClass =
    'fixed flex flex-col cursor-grab select-none rounded-xl border bg-popover text-popover-foreground shadow-lg active:cursor-grabbing'

  const shellStyle = {
    left: `min(${position.x}px, max(0px, 100vw - ${width}px))`,
    maxHeight: `calc(100dvh - ${top})`,
    maxWidth: '100vw',
    top,
    touchAction: 'none' as const,
    width,
    zIndex: 60
  }

  if (mode === 'dot') {
    return (
      <div
        className="fixed flex h-9 w-9 cursor-grab select-none items-center justify-center rounded-full border bg-popover text-popover-foreground shadow-lg active:cursor-grabbing"
        {...dragHandlers}
        ref={containerRef}
        style={{ left: position.x, top: position.y, touchAction: 'none', zIndex: 60 }}
        title={translateNow('taskboard.title')}
      >
        <span aria-hidden className="text-base leading-none">
          ⏭
        </span>
      </div>
    )
  }

  const header = (
    <div className="flex items-center gap-1.5 border-b border-border/60 px-3 py-2 text-sm font-medium">
      <span aria-hidden>⏭</span>
      {mode === 'mini' ? (
        <button
          aria-expanded={false}
          className="flex-1 truncate text-left hover:underline"
          data-no-drag
          onClick={() => setMode('expanded')}
          type="button"
        >
          {translateNow('taskboard.title')}
        </button>
      ) : (
        <span className="flex-1 truncate">{translateNow('taskboard.title')}</span>
      )}
      {mode === 'expanded' ? (
        <button
          className="rounded px-1 text-muted-foreground hover:bg-accent hover:text-foreground"
          data-no-drag
          onClick={() => commitMode('mini')}
          title={translateNow('taskboard.collapse')}
        >
          ▾
        </button>
      ) : null}
      <button
        className="rounded px-1 text-muted-foreground hover:bg-accent hover:text-foreground"
        data-no-drag
        onClick={() => commitMode('dot')}
        title={translateNow('taskboard.hide')}
      >
        ✕
      </button>
    </div>
  )

  if (mode === 'mini') {
    const first = upcoming[0]

    return (
      <div {...dragHandlers} className={shellClass} ref={containerRef} style={shellStyle}>
        {header}
        <div className="px-3 py-2 text-sm">
          {failed && jobs === null ? (
            <div className="flex items-center gap-2">
              <span className="flex-1 truncate text-muted-foreground">{translateNow('taskboard.loadFailed')}</span>
              <button
                className="rounded border px-1.5 py-0.5 text-xs hover:bg-accent"
                data-no-drag
                onClick={() => void refresh()}
              >
                {translateNow('taskboard.retry')}
              </button>
            </div>
          ) : jobs === null ? (
            <span className="text-muted-foreground">{translateNow('cron.loading')}</span>
          ) : !first ? (
            <span className="text-muted-foreground">{translateNow('cron.emptyTitleNew')}</span>
          ) : (
            <>
              <div className="truncate font-medium">{first.job.name || first.job.job_id}</div>
              <div className="mt-0.5 text-xs tabular-nums text-muted-foreground">
                ⏳ {shortCountdown(first.next, now)} · {translateNow('cron.next')}
                {fmtTime(first.next)}
              </div>
            </>
          )}
        </div>
      </div>
    )
  }

  const renderRow = (job: CronJobRow, next: Date | null) => {
    const preview = job.prompt_preview || job.script || ''
    const runnable = isRunnable(job)
    const running = runningIds.has(job.job_id) || job.state === 'running'

    const stateLabel = running
      ? translateNow('cron.states.running')
      : !runnable && job.state === 'completed'
        ? translateNow('cron.states.completed')
        : !runnable
          ? translateNow('cron.states.paused')
          : ''

    return (
      <div className="border-b border-border/50 px-3 py-2 last:border-0" key={job.job_id}>
        <div className="flex items-center gap-2">
          <span className="flex-1 truncate text-sm font-medium">{job.name || job.job_id}</span>
          {runnable ? (
            <button
              aria-label={translateNow('taskboard.runNow')}
              className="shrink-0 rounded border px-1.5 py-0.5 text-xs hover:bg-accent disabled:opacity-50"
              data-no-drag
              disabled={running || gatewayState !== 'open'}
              onClick={() => void runJob(job.job_id)}
              type="button"
            >
              {translateNow(running ? 'cron.states.running' : 'taskboard.runNow')}
            </button>
          ) : null}
        </div>
        {preview ? (
          <div className="break-words whitespace-pre-wrap text-xs text-muted-foreground">{preview}</div>
        ) : null}
        <div className="mt-0.5 text-[11px] tabular-nums text-muted-foreground">
          {next ? `${translateNow('cron.next')}${fmtTime(next)}` : translateNow('cron.noRuns')}
          {stateLabel ? ` · ${stateLabel}` : ''}
          {job.last_status ? ` · ${job.last_status}` : ''}
        </div>
        {runError?.jobId === job.job_id ? (
          <p className="mt-1 break-words text-xs text-destructive" role="alert">
            {runError.message}
          </p>
        ) : null}
      </div>
    )
  }

  return (
    <div {...dragHandlers} className={shellClass} ref={containerRef} style={shellStyle}>
      {header}
      {failed && jobs === null ? (
        <div className="flex items-center gap-2 px-3 py-3 text-sm">
          <span className="flex-1 text-muted-foreground">{translateNow('taskboard.loadFailed')}</span>
          <button
            className="rounded border px-1.5 py-0.5 text-xs hover:bg-accent"
            data-no-drag
            onClick={() => void refresh()}
          >
            {translateNow('taskboard.retry')}
          </button>
        </div>
      ) : jobs === null ? (
        <div className="px-3 py-3 text-sm text-muted-foreground">{translateNow('cron.loading')}</div>
      ) : (
        <div className="min-h-0 max-h-[420px] overflow-y-auto" data-no-drag>
          {upcoming.length === 0 && others.length === 0 ? (
            <div className="px-3 py-3 text-sm text-muted-foreground">{translateNow('cron.emptyTitleNew')}</div>
          ) : (
            <>
              {upcoming.map(({ job, next }) => renderRow(job, next))}
              {others.map(job => renderRow(job, parseTime(job.next_run_at)))}
            </>
          )}
        </div>
      )}
    </div>
  )
}
