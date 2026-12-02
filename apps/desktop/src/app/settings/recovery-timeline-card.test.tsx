import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

const hermesApiMock = vi.fn()

vi.mock('@/api/client', () => ({
  hermesApi: (request: unknown) => hermesApiMock(request)
}))

// Load once at module scope so no test's budget pays the heavy transform.
const { RecoveryTimelineCard } = await import('./recovery-timeline-card')

afterEach(() => {
  cleanup()
  hermesApiMock.mockReset()
})

function timeline(overrides: Record<string, unknown> = {}) {
  return {
    events: [
      {
        at: '2026-11-15T03:00:00',
        detail: 'owner gone',
        job_id: 'j2',
        kind: 'recovery',
        lease_fence: 7,
        status: 'unknown'
      },
      {
        at: '2026-11-15T01:00:00',
        detail: 'missed ×2 (machine off); resume_hint: kind=transient',
        job_id: 'j1',
        kind: 'missed',
        lease_fence: null,
        status: 'missed'
      }
    ],
    leases: [
      {
        acquired_at: '2026-11-15T02:00:00',
        expires_at: '2026-11-15T02:02:00',
        fence: 3,
        job_id: 'j9',
        live: true,
        owner: 'owner-a'
      }
    ],
    totals: { events: 2, leases: 1 },
    ...overrides
  }
}

it('renders merged events and lease holders', async () => {
  hermesApiMock.mockResolvedValue(timeline())
  render(<RecoveryTimelineCard />)

  await waitFor(() => expect(hermesApiMock).toHaveBeenCalled())
  expect(hermesApiMock.mock.calls[0][0]).toMatchObject({ path: '/api/recovery/timeline' })
  expect(await screen.findByText('recovery')).toBeTruthy()
  expect(screen.getByText('missed')).toBeTruthy()
  expect(screen.getByText('j2')).toBeTruthy()
  expect(screen.getByText(/resume_hint/)).toBeTruthy()
  expect(screen.getByText(/owner-a · fence 3/)).toBeTruthy()
})

it('answers the empty state when nothing was booked', async () => {
  hermesApiMock.mockResolvedValue({ events: [], leases: [], totals: { events: 0, leases: 0 } })
  render(<RecoveryTimelineCard />)

  expect(await screen.findByText('No recovery events')).toBeTruthy()
})

it('degrades to the unavailable copy when the endpoint cannot be reached', async () => {
  hermesApiMock.mockRejectedValue(new Error('no bridge'))
  render(<RecoveryTimelineCard />)

  expect(await screen.findByText('Recovery timeline unavailable')).toBeTruthy()
})
