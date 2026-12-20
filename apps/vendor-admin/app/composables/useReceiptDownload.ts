import { commercialErrorKey } from '../utils/vendorCommercial'
import { receiptDownloadPath } from '../utils/vendorTransfers'

type DownloadFailure = { status: number | undefined; data: unknown }

/** With `responseType: 'blob'` an error body arrives as a Blob too: read its JSON, or the refusal's code is lost and every refusal reads as "generic". */
async function failureOf(cause: unknown): Promise<DownloadFailure> {
  const e = cause as { statusCode?: number; status?: number; response?: { status?: number; _data?: unknown }; data?: unknown } | null
  const body = e?.response?._data ?? e?.data
  let data: unknown = body
  if (typeof Blob !== 'undefined' && body instanceof Blob) {
    try { data = JSON.parse(await body.text()) } catch { data = undefined }
  }
  return { status: e?.statusCode ?? e?.status ?? e?.response?.status, data }
}

/**
 * Saves a stored payment receipt through the console's own proxy. The file is fetched as bytes and handed to the browser as a download,
 * so a refusal (a deleted file, a lost session) shows as a message instead of a saved error page.
 */
export function useReceiptDownload() {
  const busyId = ref<string | null>(null)
  const failureKey = ref<string | null>(null)
  // A lost session ends here as it does on every other call of the console.
  const sessionEnded = useSessionEnded()

  async function download(id: string): Promise<void> {
    if (busyId.value) return
    busyId.value = id; failureKey.value = null
    try {
      const response = await $fetch.raw<Blob>(receiptDownloadPath(id), { responseType: 'blob' })
      const filename = /filename="([A-Za-z0-9._-]+)"/.exec(response.headers.get('content-disposition') ?? '')?.[1] ?? 'receipt'
      const url = URL.createObjectURL(response._data as Blob)
      const link = document.createElement('a')
      link.href = url; link.download = filename
      link.click()
      URL.revokeObjectURL(url)
    } catch (cause) {
      const failure = await failureOf(cause)
      if (failure.status === 401) await sessionEnded()
      failureKey.value = commercialErrorKey(failure)
    } finally {
      busyId.value = null
    }
  }
  return { download, busyId, failureKey }
}
