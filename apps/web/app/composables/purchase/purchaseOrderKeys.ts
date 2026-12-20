// Query keys of the purchase orders. Every key starts with `['purchase']`, the root every purchase write may refetch.
export const purchaseOrderKeys = {
  all: ['purchase'] as const,
  list: (params: object) => ['purchase', 'list', params] as const,
  detail: (id: number) => ['purchase', 'order', id] as const,
}
