import { openExternalLink } from '@/lib/external-link'

const CONNECTORS_PATH = '/connectors'

const FALLBACK_CONNECTORS_ADMIN_URL = `https://portal.nousresearch.com${CONNECTORS_PATH}`

const adminUrl = (base: string): string => {
  const origin = base.replace(/\/+$/, '')

  return origin ? `${origin}${CONNECTORS_PATH}` : FALLBACK_CONNECTORS_ADMIN_URL
}

export async function openConnectorsAdmin(): Promise<void> {
  let url = FALLBACK_CONNECTORS_ADMIN_URL

  try {
    const status = await window.hermesDesktop?.cloud?.status()

    if (status) {
      url = adminUrl(status.portalBaseUrl)
    }
  } catch {
    // The fallback still opens, and a portal link is not worth a notice.
  }

  openExternalLink(url)
}
