import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'

import { FloatingTaskBoard } from './floating-task-board'

const { requestGateway } = vi.hoisted(() => ({ requestGateway: vi.fn() }))

vi.mock('@/app/gateway/hooks/use-gateway-request', () => ({
  useGatewayRequest: () => ({ requestGateway })
}))
vi.mock('@/store/session', async () => {
  const { atom } = await import('nanostores')

  return { $gatewayState: atom('open') }
})
vi.mock('@/i18n', () => ({ translateNow: (key: string) => key }))

const jobs = [
  { job_id: 'tomorrow', name: 'Tomorrow', next_run_at: '2099-10-30T08:00:00Z' },
  {
    job_id: 'next',
    name: 'Next task',
    next_run_at: '2099-10-29T08:00:00Z',
    prompt_preview: 'Summarize local diagnostics.'
  }
]

beforeEach(() => {
  localStorage.clear()
  requestGateway.mockReset()
})

it('shows the next task, opens its description, and reports a rejected manual run', async () => {
  requestGateway.mockImplementation(async (_method, params) =>
    params.action === 'run' ? { success: false, error: 'This task is already running.' } : { jobs }
  )
  render(<FloatingTaskBoard />)

  expect(await screen.findByText('Next task')).toBeTruthy()
  expect(screen.queryByText('Tomorrow')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'taskboard.title' }))
  expect(screen.getByText('Summarize local diagnostics.')).toBeTruthy()
  fireEvent.click(screen.getAllByRole('button', { name: 'taskboard.runNow' })[0])

  expect(requestGateway).toHaveBeenCalledWith('cron.manage', { action: 'run', name: 'next' })
  expect((await screen.findByRole('alert')).textContent).toBe('This task is already running.')
})
