import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

const hermesApiMock = vi.fn()

// The panel speaks the plugin SDK (the plugin fence forbids `@/…` imports), so
// the seam is the SDK's hermesApi re-export — keep the rest of the SDK real.
vi.mock('@hermes/plugin-sdk', async importOriginal => {
  const actual = await importOriginal<Record<string, unknown>>()

  return { ...actual, hermesApi: (request: unknown) => hermesApiMock(request) }
})

// Load once at module scope so no test's budget pays the heavy transform.
const { CronLedgerPanel } = await import('./cron-ledger-panel')

afterEach(() => {
  cleanup()
  hermesApiMock.mockReset()
})

it('renders the missed-run ledger and delivery receipt blocks', async () => {
  hermesApiMock.mockResolvedValue({
    deliveries: [
      { delivery_outcome: 'failed', finished_at: '2026-11-15T03:05:00', id: 'd1', job_id: 'j4', status: 'failed' },
      { delivery_outcome: 'delivered', finished_at: '2026-11-15T02:05:00', id: 'd2', job_id: 'j3', status: 'completed' }
    ],
    deliveries_total: 2,
    missed: [
      {
        error: 'missed ×2 (machine off); resume_hint: kind=transient',
        finished_at: '2026-11-15T01:00:00',
        id: 'm1',
        job_id: 'j1',
        scheduled_instant: '2026-11-15T00:00:00'
      }
    ],
    missed_total: 1
  })
  render(<CronLedgerPanel />)

  await waitFor(() => expect(hermesApiMock).toHaveBeenCalled())
  expect(hermesApiMock.mock.calls[0][0]).toMatchObject({ path: '/api/cron/ledger' })
  expect(await screen.findByText(/Missed-run ledger/)).toBeTruthy()
  expect(screen.getByText(/Delivery receipts/)).toBeTruthy()
  expect(screen.getByText(/resume_hint/)).toBeTruthy()
  expect(screen.getByText('failed')).toBeTruthy()
  expect(screen.getByText('delivered')).toBeTruthy()
})

it('answers the empty state for both blocks when nothing was booked', async () => {
  hermesApiMock.mockResolvedValue({
    deliveries: [],
    deliveries_total: 0,
    missed: [],
    missed_total: 0
  })
  render(<CronLedgerPanel />)

  await waitFor(() => expect(hermesApiMock).toHaveBeenCalled())
  expect(screen.getAllByText('Nothing booked').length).toBe(2)
})

it('degrades to the unavailable copy when the ledger cannot be read', async () => {
  hermesApiMock.mockRejectedValue(new Error('no bridge'))
  render(<CronLedgerPanel />)

  await waitFor(() => expect(hermesApiMock).toHaveBeenCalled())
  expect(screen.getAllByText('Ledger unavailable').length).toBe(2)
})
