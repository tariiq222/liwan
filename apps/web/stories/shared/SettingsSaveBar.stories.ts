import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { reactive } from 'vue'
import SettingsPage from '@liwan/ui/app/components/shared/layout/SettingsPage.vue'
import SettingsCard from '@liwan/ui/app/components/shared/layout/SettingsCard.vue'
import SettingsSaveBar from '@liwan/ui/app/components/shared/layout/SettingsSaveBar.vue'
import { storyContext } from '../support/context'

// The page provides the registry and renders the bar after its cards; each SharedSettingsCard registers itself instead
// of drawing a footer. Editing any input switches the saved status to page actions.
function cards(count: number, state: 'edited' | 'failed' | 'saved' | 'default') {
  const titles = ['المتابعة', 'الظهور']
  return reactive(Array.from({ length: count }, (_, index) => ({
    id: `card-${index}`,
    title: titles[index] ?? `بطاقة ${index + 1}`,
    dirty: state === 'edited' || state === 'failed',
    defaultPending: state === 'default',
    saving: false,
    reloading: false,
    conflict: false,
    message: state === 'failed' && index === 0 ? 'تعذّر حفظ الإعدادات الآن' : '',
    reloadFailed: false,
  })))
}

const meta = {
  title: 'Shared/SettingsSaveBar',
  component: SettingsSaveBar,
  parameters: {
    layout: 'fullscreen',
    a11y: { test: 'error' },
    ...storyContext('packages/ui/app/components/shared/layout/SettingsPage.vue:37', 'يعرض الشريط حالة الحفظ، وحين تنتظر بطاقة اعتماد إعدادها الافتراضي يعرض زر اعتماده، وعند تعديل بطاقة أو فشل حفظها يتيح حفظ كل التغييرات أو التراجع عنها. يظهر خطأ كل بطاقة داخلها.'),
  },
} satisfies Meta<typeof SettingsSaveBar>
export default meta
type Story = StoryObj<typeof meta>

const page = (state: 'edited' | 'failed' | 'saved' | 'default'): Story['render'] => () => ({
  components: { SettingsPage, SettingsCard },
  setup: () => ({
    cards: cards(2, state),
    clear: (card: { dirty: boolean; defaultPending: boolean; message: string }) => { card.dirty = false; card.defaultPending = false; card.message = '' },
    revert: (card: { dirty: boolean; message: string }) => { card.dirty = false; card.message = '' },
  }),
  template: `<main class="liwan-shell-main"><SettingsPage>
    <div class="grid gap-4">
      <SettingsCard v-for="card in cards" :key="card.id" v-bind="card" :can-edit="true" @save="clear(card)" @revert="revert(card)" @reload="() => undefined">
        <UFormField orientation="horizontal" label="محاولات إضافية" description="عدد مرات إعادة الاتصال قبل الإغلاق." name="attempts">
          <UInputNumber :id="card.id + '-attempts'" :model-value="2" class="w-full" @update:model-value="card.dirty = true" />
        </UFormField>
      </SettingsCard>
    </div>
  </SettingsPage></main>`,
})

export const Saved: Story = { name: 'كل التغييرات محفوظة', render: page('saved') }
export const DefaultPending: Story = { name: 'إعداد افتراضي لم يُعتمد', render: page('default') }
export const Edited: Story = { name: 'بطاقتان غير محفوظتين', render: page('edited') }
export const SaveFailed: Story = { name: 'تعذّر حفظ بطاقة', render: page('failed') }
