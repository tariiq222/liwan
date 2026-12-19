import { commercialErrorKey } from '../utils/vendorCommercial'
import { receiptDownloadPath } from '../utils/vendorTransfers'

/**
 * Saves a stored payment receipt through the console's own proxy. The file is fetched as bytes and handed to the browser as a download,
 * so a refusal (a deleted file, a lost session) shows as a message instead of a saved error page.
 */
export function useReceiptDownload() {
  const busyId = ref<string | null>(null)
  const failureKey = ref<string | null>(null)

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
      failureKey.value = commercialErrorKey(cause)
    } finally {
      busyId.value = null
    }
  }
  return { download, busyId, failureKey }
}
