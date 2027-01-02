import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import arHr from '../../../../i18n/locales/ar/hr.json'
import enHr from '../../../../i18n/locales/en/hr.json'

const filename = resolve(import.meta.dirname, '../employees/[employeeId].vue')
const code = ts.transpileModule(compileScript(parse(readFileSync(filename, 'utf8'), { filename }).descriptor, { id: 'employee-archive' }).content, {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, esModuleInterop: true },
}).outputText

/** The page's confirmation key, from its real script; `mayDecide` is false for the vendor support account. */
function archiveConfirmKey(mayDecide: boolean): string {
  const query = () => ({ data: Vue.ref(undefined), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: () => undefined })
  const mutation = () => ({ mutateAsync: async () => undefined, isPending: Vue.ref(false), error: Vue.ref(null), reset: () => undefined })
  const modules: Record<string, unknown> = {
    vue: Vue,
    '@/composables/useHrEmployees': { useHrEmployee: query, useArchiveHrEmployee: mutation, useUnarchiveHrEmployee: mutation },
    '@/composables/useHrDepartures': { useHrEmployeeDeparture: query },
    '@/composables/useHrPayrollCompensation': { useHrCompensation: query },
    '@/composables/useEmployeeAccounts': { useEmployeeAccountBridge: () => ({ available: Vue.ref(true) }) },
  }
  const globals: Record<string, unknown> = {
    ref: Vue.ref, computed: Vue.computed,
    useHrSettlement: query, useHrEosEstimate: query, useSaveHrSettlement: mutation, useConfirmHrSettlement: mutation,
    usePayrollConflict: () => ({ failure: Vue.ref(null), conflict: Vue.ref(false), reloading: Vue.ref(false), reloadFailure: Vue.ref(null), reload: () => undefined }),
    useRoute: () => ({ params: { employeeId: '7' }, query: {}, hash: '', path: '/hr/employees/7' }),
    useRecordListPaths: () => Vue.ref(['/hr']),
    useI18n: () => ({ t: (key: string) => key }), useAccess: () => ({ can: () => true, mayDecide: Vue.ref(mayDecide) }),
    useMe: () => ({ me: Vue.ref(null) }), useHydrated: () => Vue.ref(true),
  }
  const exports: { default?: { setup: (props: object, ctx: object) => Record<string, any> } } = {}
  new Function('require', 'exports', ...Object.keys(globals), code)((specifier: string) => modules[specifier] ?? {}, exports, ...Object.values(globals))
  return Vue.effectScope().run(() => exports.default!.setup({}, { expose: () => undefined, attrs: {}, slots: {}, emit: () => undefined }))!.archiveConfirmKey.value
}

describe('the employee archive confirmation', () => {
  it('tells the support account that the sign-in account stays open', () => {
    expect(archiveConfirmKey(true)).toBe('hr.employee.archiveConfirm')
    expect(archiveConfirmKey(false)).toBe('hr.employee.archiveConfirmSupport')
    for (const locale of [arHr, enHr]) expect(locale.hr.employee.archiveConfirmSupport).toBeTruthy()
    expect(enHr.hr.employee.archiveConfirmSupport).toContain('stays open')
  })
})
