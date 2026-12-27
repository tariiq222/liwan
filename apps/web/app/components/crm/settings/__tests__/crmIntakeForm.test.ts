import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import * as Vue from 'vue'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
import { ApiError } from '../../../../composables/useApi'
import * as intake from '../../../../utils/crmIntake'
import * as feedback from '../../../../utils/formFeedback'

describe('CRM intake routing', () => {
  it('offers only eligible CRM agents as the intake owner', async () => {
    const pass = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h('div', attrs, slots.default?.()) })
    const mutation = () => ({ isPending: Vue.ref(false) })
    const html = await renderShared(resolve(import.meta.dirname, '../CrmIntakeForm.vue'), {}, {}, {
      globals: { reactive: Vue.reactive, useToast: () => ({ add() {} }) },
      modules: {
        '@/composables/useApi': { ApiError },
        '@/composables/crm/useCrmIntakes': { useCreateCrmIntake: mutation, usePatchCrmIntake: mutation },
        '@/composables/crm/useCrmLists': { useCrmSources: () => ({ data: Vue.ref({ items: [] }), isLoading: Vue.ref(false) }) },
        '@/composables/settings/useApprovalSettingsLock': { useApprovalSettingsLock: () => ({ locked: Vue.ref(false), reason: Vue.ref(null) }) },
        '@/utils/crmIntake': intake,
        '@/utils/formFeedback': feedback,
      },
      stubs: Object.fromEntries(['UForm', 'UFormField', 'UInput', 'USelect', 'URadioGroup', 'USwitch', 'SharedUnsavedChanges', 'SharedFormSection', 'SharedSettingRow', 'SharedFormActions', 'SharedPersonPicker'].map(tag => [tag, pass])),
    })
    expect(html).toContain('endpoint="/api/v1/crm/agents"')
  })
})
