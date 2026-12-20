import type { CatalogReleaseView, VendorListEnvelope } from '@/utils/vendorCommercial'

/** Typed access to the applications releases that agreements are made from. */
export function useVendorCommercial() {
  const { request } = useVendorApi()
  return {
    /** Newest first. */
    releases: () => request<VendorListEnvelope<CatalogReleaseView>>('commercial/catalog/releases').then(r => r.items),
    createRelease: (body: { catalog_version: string; reason: string }) => request<CatalogReleaseView>('commercial/catalog/releases', { method: 'POST', body }),
  }
}
