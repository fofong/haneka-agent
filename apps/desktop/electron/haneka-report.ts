export interface HanekaReportDraft {
  error_code?: string
  expected?: string
  reproduction?: string
  route?: string
  actual?: string
}

export interface HanekaReportMetadata {
  appVersion: string
  platform: string
}

export interface HasuReportReceipt {
  reportId: string
}

export const HANEKA_REPORT_ENDPOINT = 'https://hongyun.dev/hasu/api/v1/reports'

const FIELD_LIMITS = {
  app_version: 80,
  platform: 80,
  route: 180,
  error_code: 120,
  reproduction: 3000,
  expected: 3000,
  actual: 3000
} as const

function text(value: unknown, max: number): string {
  return typeof value === 'string' ? value.replaceAll(String.fromCharCode(0), '').trim().slice(0, max) : ''
}

export function buildHanekaReport(draft: HanekaReportDraft, metadata: HanekaReportMetadata) {
  const report = {
    app_version: text(metadata.appVersion, FIELD_LIMITS.app_version),
    platform: text(metadata.platform, FIELD_LIMITS.platform),
    route: text(draft.route, FIELD_LIMITS.route),
    error_code: text(draft.error_code, FIELD_LIMITS.error_code),
    reproduction: text(draft.reproduction, FIELD_LIMITS.reproduction),
    expected: text(draft.expected, FIELD_LIMITS.expected),
    actual: text(draft.actual, FIELD_LIMITS.actual)
  }

  if (!report.reproduction && !report.actual) {
    throw new Error('Add reproduction steps or describe what happened before submitting.')
  }

  return report
}

export async function submitHanekaReport(
  draft: HanekaReportDraft,
  metadata: HanekaReportMetadata,
  request: typeof fetch = fetch
): Promise<HasuReportReceipt> {
  const report = buildHanekaReport(draft, metadata)

  const response = await request(HANEKA_REPORT_ENDPOINT, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(report),
    redirect: 'error',
    signal: AbortSignal.timeout(15_000)
  })

  if (!response.ok) {
    if (response.status === 429) {
      throw new Error('Haneka report service is busy. Try again in a minute.')
    }

    throw new Error(`Haneka report service returned HTTP ${response.status}.`)
  }

  const value: unknown = await response.json()

  if (!value || typeof value !== 'object' || !('report_id' in value) || typeof value.report_id !== 'string') {
    throw new Error('Haneka report service returned an invalid receipt.')
  }

  return { reportId: value.report_id }
}
