import { ref } from 'vue'
import type { Meta, StoryObj } from '@storybook/vue3-vite'
import SettingsPage from '@liwan/ui/app/components/shared/layout/SettingsPage.vue'
import SettingsNavList from '@liwan/ui/app/components/shared/layout/SettingsNavList.vue'
import SettingsNavRow from '@liwan/ui/app/components/shared/layout/SettingsNavRow.vue'
import { storyContext } from '../support/context'

const meta = {
  title: 'Shared/SettingsNavList',
  component: SettingsNavList,
  parameters: {
    layout: 'fullscreen',
    a11y: { test: 'error' },
    ...storyContext('apps/web/app/pages/settings/messaging/index.vue:152', 'مجموعة هادئة لصفوف التنقّل والإعدادات: عنوان اختياري بمعين السدو ووصف وإجراءات على جهة النهاية، فوق بطاقة تفصل صفوفها بخطوط دقيقة.'),
  },
  args: {
    id: 'organization',
    title: 'المنشأة والهوية',
    description: 'البيانات الأساسية والشعار وتفضيلات العمل.',
  },
  render: args => ({
    components: { SettingsPage, SettingsNavList, SettingsNavRow },
    setup() {
      const digest = ref(true)
      return { args, digest }
    },
    template: `<main class="liwan-shell-main"><SettingsPage>
      <SettingsNavList v-bind="args">
        <SettingsNavRow
          label="ملف المنشأة"
          summary="الاسم الرسمي، الرقم الضريبي، والعنوان الوطني."
          icon="i-lucide-building-2"
          tint="indigo"
          to="/settings/company"
          status="ok"
        />
        <SettingsNavRow
          label="الفروع والمواقع"
          summary="إدارة الفروع المسجّلة وتعيين مسؤول لكل فرع."
          icon="i-lucide-map-pin"
          tint="teal"
          to="/settings/branches"
          badge="٣ فروع"
          badge-tone="info"
        />
        <SettingsNavRow
          label="الملخص اليومي بالبريد"
          summary="إرسال تقرير صباحي بأهم التنبيهات للإدارة."
          icon="i-lucide-mail"
          tint="sky"
        >
          <USwitch v-model="digest" aria-label="الملخص اليومي بالبريد" />
        </SettingsNavRow>
      </SettingsNavList>
      <SettingsNavList id="integrations" title="الربط والأمان" description="القنوات الخارجية وضوابط الدخول.">
        <template #actions>
          <UButton color="neutral" variant="outline" size="sm" label="سجل النشاط" to="/settings/audit" />
        </template>
        <SettingsNavRow
          label="الربط والتكاملات"
          summary="البريد، الرسائل، ومفاتيح التكامل الخارجية."
          icon="i-lucide-plug"
          tint="amber"
          to="/settings/integrations"
          status="warn"
          badge="يحتاج مراجعة"
          badge-tone="warning"
        />
        <SettingsNavRow
          label="تصدير بيانات المنشأة"
          summary="تنزيل نسخة أرشيفية كاملة بصيغة قياسية."
          icon="i-lucide-download"
          tint="coral"
          to="/settings/export"
          disabled
          disabled-reason="متاح فقط لمالك المنشأة بعد تفعيل التحقق الثنائي."
        />
      </SettingsNavList>
    </SettingsPage></main>`,
  }),
} satisfies Meta<typeof SettingsNavList>

export default meta
type Story = StoryObj<typeof meta>

export const Grouped: Story = { name: 'مجموعات تنقّل وتحكّم' }

export const WithoutHeader: Story = {
  name: 'بطاقة بلا عنوان قسم',
  args: { id: undefined, title: undefined, description: undefined },
}
