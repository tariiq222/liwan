import { useMutation } from '@tanstack/vue-query'
import { saveBlob } from '../../utils/saveBlob'

const FALLBACK_FILENAME = 'purchase-order.pdf'

/** A PDF keeps the session/company guards and the filename returned by the server. */
export function usePurchasePdf() {
  const { $download } = useApi()
  return useMutation({
    mutationFn: async ({ id, locale }: { id: number; locale: string }) => {
      const { blob, filename } = await $download(`/api/v1/purchase/orders/${id}/pdf`, { query: { lang: locale === 'en' ? 'en' : 'ar' } })
      saveBlob(blob, filename ?? FALLBACK_FILENAME)
    },
  })
}
