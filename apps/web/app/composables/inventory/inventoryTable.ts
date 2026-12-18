import { computed, type Ref } from 'vue'
import type { TableColumn } from '@nuxt/ui'

/** The flag SharedDataTable reads to give a column the spare width; TanStack's `ColumnMeta` does not declare it. */
export function titleMeta<Row>(): TableColumn<Row>['meta'] {
  return { title: true } as TableColumn<Row>['meta']
}

/** A select's model for a choice held as `number | null`: the select speaks `undefined` for «nothing chosen». */
export function nullableModel<T>(source: Ref<T | null>) {
  return computed<T | undefined>({
    get: () => source.value ?? undefined,
    set: (value) => { source.value = value ?? null },
  })
}
