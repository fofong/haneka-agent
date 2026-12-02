import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

const hermesApiMock = vi.fn()

vi.mock('@/api/client', () => ({
  hermesApi: (request: unknown) => hermesApiMock(request)
}))

// Load once at module scope so no test's budget pays the heavy transform.
const { ApprovalsInboxCard } = await import('./approvals-inbox-card')

afterEach(() => {
  cleanup()
  hermesApiMock.mockReset()
})

it('lists pending approvals with session and command', async () => {
  hermesApiMock.mockResolvedValue({
    items: [
      {
        command: 'rm -rf /tmp/x',
        description: 'clean tmp',
        pattern_key: 'rm',
        request_id: 'r1',
        session_key: 'sess-a'
      },
      { command: 'sudo reboot', pattern_key: 'sudo', request_id: 'r2', session_key: 'sess-b' }
    ],
    total: 2
  })
  render(<ApprovalsInboxCard />)

  await waitFor(() => expect(hermesApiMock).toHaveBeenCalled())
  expect(hermesApiMock.mock.calls[0][0]).toMatchObject({ path: '/api/approvals/inbox' })
  expect(await screen.findByText('2 pending')).toBeTruthy()
  expect(screen.getByText('rm -rf /tmp/x')).toBeTruthy()
  expect(screen.getByText('sess-b')).toBeTruthy()
  expect(screen.getByText('clean tmp')).toBeTruthy()
})

it('answers the empty state when nothing is pending', async () => {
  hermesApiMock.mockResolvedValue({ items: [], total: 0 })
  render(<ApprovalsInboxCard />)

  expect(await screen.findByText('Nothing pending approval')).toBeTruthy()
})

it('degrades to the unavailable copy when the queue cannot be read', async () => {
  hermesApiMock.mockRejectedValue(new Error('no bridge'))
  render(<ApprovalsInboxCard />)

  expect(await screen.findByText('Approvals inbox unavailable')).toBeTruthy()
})
