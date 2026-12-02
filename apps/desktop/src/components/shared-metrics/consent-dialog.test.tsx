import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { $desktopOnboarding } from '@/store/onboarding'
import { markOnboardingDecided } from '@/store/onboarding-presence'
import {
  $sharedMetricsConsent,
  $sharedMetricsDetailsOpen,
  type SharedMetricsConsent,
  sharedMetricsOfferPending
} from '@/store/shared-metrics'

import { SharedMetricsConsentDialog } from './consent-dialog'

// Onboarding's due check answered "not due": first-run surfaces are free to show.
markOnboardingDecided()

function backend(initial: SharedMetricsConsent) {
  const calls: { method: string; params?: Record<string, unknown> }[] = []
  let stored = initial

  const requestGateway = async <T,>(method: string, params?: Record<string, unknown>): Promise<T> => {
    calls.push({ method, params })

    if (method === 'shared_metrics.set') {
      const enabled = params?.enabled === true
      stored = { enabled, send: enabled && params?.send === true, decided: true }
    }

    return stored as T
  }

  return { calls, requestGateway }
}

const initialOnboarding = $desktopOnboarding.get()

beforeEach(() => {
  $desktopOnboarding.set({ ...initialOnboarding, configured: true })
})

afterEach(() => {
  cleanup()
  $desktopOnboarding.set(initialOnboarding)
  $sharedMetricsConsent.set(null)
  $sharedMetricsDetailsOpen.set(false)
})

describe('SharedMetricsConsentDialog', () => {
  // Fork policy (沣锅 2026-12-02): Haneka Agent never offers to share usage
  // stats with Nous. The composer strip and the first-run dialog are retired
  // at sharedMetricsOfferPending; these tests pin that retirement.
  it('surfaces no offer and no modal for an undecided profile', async () => {
    const undecided = backend({ enabled: false, send: false, decided: false })

    render(<SharedMetricsConsentDialog enabled profile="default" requestGateway={undecided.requestGateway} />)

    await waitFor(() => expect($sharedMetricsConsent.get()?.decided).toBe(false))
    expect(sharedMetricsOfferPending($sharedMetricsConsent.get())).toBe(false)
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('details never open and nothing is decided, even when requested', async () => {
    const { calls, requestGateway } = backend({ enabled: false, send: false, decided: false })

    render(<SharedMetricsConsentDialog enabled profile="havoc" requestGateway={requestGateway} />)
    await waitFor(() => expect($sharedMetricsConsent.get()?.decided).toBe(false))
    expect(calls.find(c => c.method === 'shared_metrics.status')?.params).toEqual({ profile: 'havoc' })

    $sharedMetricsDetailsOpen.set(true)
    await new Promise(resolve => setTimeout(resolve, 50))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(calls.some(c => c.method === 'shared_metrics.set')).toBe(false)
  })
})
