import { describe, expect, it, vi } from 'vitest'

import { buildHasuReport, HASU_REPORT_ENDPOINT, submitHasuReport } from './hasu-report'

describe('HaSu report submission', () => {
  it('sends only the bounded report fields to the fixed HaSu endpoint', async () => {
    const request = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(JSON.stringify({ ok: true, report_id: 'report-123' }), { status: 201 })
    )

    await expect(
      submitHasuReport(
        { reproduction: '  steps  ', actual: '  error\u0000 details  ', route: '/settings' },
        { appVersion: '1.2.3', platform: 'darwin' },
        request
      )
    ).resolves.toEqual({ reportId: 'report-123' })

    expect(request).toHaveBeenCalledOnce()
    expect(request.mock.calls[0][0]).toBe(HASU_REPORT_ENDPOINT)
    expect(JSON.parse(String(request.mock.calls[0][1]?.body))).toEqual({
      app_version: '1.2.3',
      platform: 'darwin',
      route: '/settings',
      error_code: '',
      reproduction: 'steps',
      expected: '',
      actual: 'error details'
    })
  })

  it('rejects empty reports and caps oversized fields before submission', async () => {
    const request = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(JSON.stringify({ report_id: 'report-123' }), { status: 201 })
    )

    expect(() => buildHasuReport({}, { appVersion: '1', platform: 'mac' })).toThrow(/Add reproduction/)
    await expect(
      submitHasuReport({ actual: 'x'.repeat(4000) }, { appVersion: '1', platform: 'mac' }, request)
    ).resolves.toEqual({ reportId: 'report-123' })
    expect(request).toHaveBeenCalledOnce()
    const body = JSON.parse(String(request.mock.calls[0][1]?.body)) as { actual: string }
    expect(body.actual).toHaveLength(3000)
  })

  it('does not follow redirects or accept malformed receipts', async () => {
    const redirected = vi.fn<typeof fetch>().mockResolvedValue(new Response(null, { status: 302 }))
    await expect(
      submitHasuReport({ actual: 'failure' }, { appVersion: '1', platform: 'mac' }, redirected)
    ).rejects.toThrow(/HTTP 302/)

    const malformed = vi.fn<typeof fetch>().mockResolvedValue(new Response('{}', { status: 201 }))
    await expect(
      submitHasuReport({ actual: 'failure' }, { appVersion: '1', platform: 'mac' }, malformed)
    ).rejects.toThrow(/invalid receipt/)
  })
})
