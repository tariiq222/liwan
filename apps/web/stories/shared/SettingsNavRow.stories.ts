import { ref } from 'vue'
import type { Meta, StoryObj } from '@storybook/vue3-vite'
import SettingsPage from '@liwan/ui/app/components/shared/layout/SettingsPage.vue'
import SettingsNavList from '@liwan/ui/app/components/shared/layout/SettingsNavList.vue'
import SettingsNavRow from '@liwan/ui/app/components/shared/layout/SettingsNavRow.vue'
import { storyContext } from '../support/context'

const meta = {
  title: 'Shared/SettingsNavRow',
  component: SettingsNavRow,
  parameters: {
    layout: 'fullscreen',
    a11y: { test: 'error' },
    ...storyContext('apps/web/app/pages/settings/messaging/index.vue:158', 'صف تنقّل أو تحكّم مضمّن داخل قائمة الإعدادات: أيقونة ملوّنة بلطف، عنوان، نقطة حالة وشارة اختيارية، ملخص، وسبب تعطيل واضح. يتحوّل إلى رابط بسهم عند وجود وجهة، أو زر عند التفعيل بالنقر، أو صف تحكّم مضمّن عند تمرير عنصر في الفتحة الافتراضية.'),
  },
  args: {
    label: 'إعدادات البريد الإلكتروني',
    summary: 'الخادم المرسل وتوقيع الرسائل الصادرة.',
    icon: 'i-lucide-mail',
    tint: 'blue',
    to: '/settings/email',
    status: 'ok',
  },
  render: args => ({
    components: { SettingsPage, SettingsNavList, SettingsNavRow },
    setup() {
      const enabled = ref(true)
      return { args, enabled }
    },
    template: `<main class="liwan-shell-main"><SettingsPage>
      <SettingsNavList id="nav-rows" title="أنماط الصفوف" description="رابط بأيقونة ملوّنة ونقطة حالة، صف تحكّم بمفتاح، وصف معطّل بسبب.">
        <SettingsNavRow v-bind="args" />
        <SettingsNavRow
          label="التحقق الثنائي"
          summary="يتطلب رمزًا إضافيًا عند تسجيل الدخول من جهاز جديد."
          icon="i-lucide-shield-check"
          tint="emerald"
          status="warn"
          badge="موصى به"
          badge-tone="warning"
          to="/settings/security"
        />
        <SettingsNavRow
          label="التنبيهات الفورية"
          summary="إشعار فوري داخل التطبيق عند وصول طلب جديد."
          icon="i-lucide-bell"
          tint="violet"
        >
          <USwitch v-model="enabled" aria-label="التنبيهات الفورية" />
        </SettingsNavRow>
        <SettingsNavRow
          label="مزامنة الدليل الخارجي"
          summary="ربط حسابات الموظفين تلقائيًا مع مزوّد الهوية."
          icon="i-lucide-refresh-cw"
          tint="coral"
          to="/settings/directory"
          status="off"
          disabled
          disabled-reason="يتطلب تفعيل باقة الأعمال أو المؤسسات أولًا."
        />
      </SettingsNavList>
    </SettingsPage></main>`,
  }),
} satisfies Meta<typeof SettingsNavRow>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = { name: 'روابط ومفتاح وصف معطّل' }

export const ClickableRow: Story = {
  name: 'صف قابل للنقر كزر',
  render: () => ({
    components: { SettingsPage, SettingsNavList, SettingsNavRow },
    setup() {
      const clicks = ref(0)
      return { clicks }
    },
    template: `<main class="liwan-shell-main"><SettingsPage>
      <SettingsNavList id="actions" title="إجراءات سريعة">
        <SettingsNavRow
          label="تحديث ذاكرة التخزين المؤقت"
          summary="إعادة تحميل صلاحيات القائمة دون تسجيل الخروج."
          icon="i-lucide-sparkles"
          tint="indigo"
          status="info"
          clickable
          @select="clicks += 1"
        >
          <template #trailing>
            <span class="text-xs text-muted">{{ clicks ? \`تم التنفيذ (\${clicks})\` : 'جاهز' }}</span>
          </template>
        </SettingsNavRow>
      </SettingsNavList>
    </SettingsPage></main>`,
  }),
}

export const AllTints: Story = {
  name: 'جميع ألوان الأيقونات',
  render: () => ({
    components: { SettingsPage, SettingsNavList, SettingsNavRow },
    setup() {
      const items = [
        { tint: 'ink', label: 'أساسي (ink)', icon: 'i-lucide-sliders-horizontal', status: 'ok' },
        { tint: 'indigo', label: 'نيلي (indigo)', icon: 'i-lucide-building-2', status: 'ok' },
        { tint: 'emerald', label: 'زمردي (emerald)', icon: 'i-lucide-shield-check', status: 'ok' },
        { tint: 'coral', label: 'مرجاني (coral)', icon: 'i-lucide-heart-pulse', status: 'warn' },
        { tint: 'blue', label: 'أزرق (blue)', icon: 'i-lucide-users', status: 'info' },
        { tint: 'teal', label: 'فيروزي (teal)', icon: 'i-lucide-map-pin', status: 'ok' },
        { tint: 'violet', label: 'بنفسجي (violet)', icon: 'i-lucide-sparkles', status: 'info' },
        { tint: 'amber', label: 'كهرماني (amber)', icon: 'i-lucide-bell', status: 'warn' },
        { tint: 'sky', label: 'سماوي (sky)', icon: 'i-lucide-cloud', status: 'off' },
      ] as const
      return { items }
    },
    template: `<main class="liwan-shell-main"><SettingsPage>
      <SettingsNavList id="tints" title="لوحة ألوان أيقونات الإعدادات">
        <SettingsNavRow
          v-for="item in items"
          :key="item.tint"
          :label="item.label"
          :icon="item.icon"
          :tint="item.tint"
          :status="item.status"
          summary="معاينة التباين في الوضعين الفاتح والداكن."
          to="/settings"
        />
      </SettingsNavList>
    </SettingsPage></main>`,
  }),
}
