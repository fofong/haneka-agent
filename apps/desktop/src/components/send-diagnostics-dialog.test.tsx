import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { $sendDiagnostics } from '@/store/send-diagnostics'

import { SendDiagnosticsHost } from './send-diagnostics-dialog'

describe('SendDiagnosticsHost for Haneka', () => {
  afterEach(() => {
    cleanup()
    $sendDiagnostics.set(null)
    vi.restoreAllMocks()
  })

  it('previews the exact report fields and submits only after explicit confirmation', async () => {
    const submitHanekaReport = vi.fn().mockResolvedValue({ reportId: 'report-123' })
    const original = window.hermesDesktop
    Object.defineProperty(window, 'hermesDesktop', {
      configurable: true,
      value: {
        productVariant: 'hasu',
        getVersion: vi.fn(() => new Promise<never>(() => {})),
        submitHanekaReport
      }
    })
    $sendDiagnostics.set({
      actual: 'The settings page failed.',
      expected: 'Settings should load.',
      reproduction: 'Open Settings.',
      route: '/settings',
      phase: 'consent'
    })

    try {
      render(<SendDiagnosticsHost />)
      expect(screen.getByText(/conversations, logs, keys, and configuration are not collected automatically/)).toBeTruthy()
      expect(screen.getByText(/https:\/\/hongyun\.dev\/hasu\/api\/v1\/reports/)).toBeTruthy()
      expect((screen.getByLabelText('What happened? (required)') as HTMLTextAreaElement).value).toBe('The settings page failed.')
      expect(submitHanekaReport).not.toHaveBeenCalled()

      fireEvent.click(screen.getByRole('button', { name: 'Submit report' }))
      await waitFor(() => expect(submitHanekaReport).toHaveBeenCalledOnce())
      expect(screen.getByText('Report ID: report-123')).toBeTruthy()
    } finally {
      Object.defineProperty(window, 'hermesDesktop', { configurable: true, value: original })
    }
  })
})
