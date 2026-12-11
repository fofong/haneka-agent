import { describe, expect, it, vi } from 'vitest'

import { buildHanekaReport, HANEKA_REPORT_ENDPOINT, submitHanekaReport } from './haneka-report'

describe('Haneka report submission', () => {
  it('sends only the bounded report fields to the fixed Haneka endpoint', async () => {
    const request = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(JSON.stringify({ ok: true, report_id: 'report-123' }), { status: 201 })
    )

    await expect(
      submitHanekaReport(
        { reproduction: '  steps  ', actual: '  error\u0000 details  ', route: '/settings' },
        { appVersion: '1.2.3', platform: 'darwin' },
        request
      )
    ).resolves.toEqual({ reportId: 'report-123' })

    expect(request).toHaveBeenCalledOnce()
    expect(request.mock.calls[0][0]).toBe(HANEKA_REPORT_ENDPOINT)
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

    expect(() => buildHanekaReport({}, { appVersion: '1', platform: 'mac' })).toThrow(/Add reproduction/)
    await expect(
      submitHanekaReport({ actual: 'x'.repeat(4000) }, { appVersion: '1', platform: 'mac' }, request)
    ).resolves.toEqual({ reportId: 'report-123' })
    expect(request).toHaveBeenCalledOnce()
    const body = JSON.parse(String(request.mock.calls[0][1]?.body)) as { actual: string }
    expect(body.actual).toHaveLength(3000)
  })

  it('does not follow redirects or accept malformed receipts', async () => {
    const redirected = vi.fn<typeof fetch>().mockResolvedValue(new Response(null, { status: 302 }))
    await expect(
      submitHanekaReport({ actual: 'failure' }, { appVersion: '1', platform: 'mac' }, redirected)
    ).rejects.toThrow(/HTTP 302/)

    const malformed = vi.fn<typeof fetch>().mockResolvedValue(new Response('{}', { status: 201 }))
    await expect(
      submitHanekaReport({ actual: 'failure' }, { appVersion: '1', platform: 'mac' }, malformed)
    ).rejects.toThrow(/invalid receipt/)
  })
})
