import type { Meta, StoryObj } from '@storybook/vue3-vite'
import WorkWeekForm from '../../app/components/hr/WorkWeekForm.vue'
import type { HrWorkSchedule } from '@liwan/contracts'
import { storyContext } from '../support/context'

const settings: HrWorkSchedule = {
  default_schedule: { id: 7, name: 'دوام الأحد إلى الخميس', tz: 'Asia/Riyadh', two_weeks: false, hours_per_week: 40, active: true, attendances: (['6', '0', '1', '2', '3'] as const).map(dayofweek => ({ dayofweek, day_period: 'morning', hour_from: 8, hour_to: 16, week_type: null })) },
  choices: [{ id: 7, name: 'دوام الأحد إلى الخميس' }, { id: 9, name: 'الدوام المرن' }],
  other_schedule_employee_count: 2,
}
const meta = {
  title: 'HR/WorkWeekForm', component: WorkWeekForm,
  parameters: storyContext('apps/web/app/pages/settings/apps/hr/index.vue:249', 'أسبوع العمل في أساس الموارد البشرية، مستقل عن تفعيل المناوبات؛ تعديل الجدول وتغيير الافتراضي بطاقتان تحفظان من شريط الإعدادات.'),
  args: { settings, canEdit: true, reloadSettings: async () => settings },
} satisfies Meta<typeof WorkWeekForm>
export default meta
type Story = StoryObj<typeof meta>
export const Default: Story = {}
export const ReadOnly: Story = { args: { canEdit: false } }
export const WithoutDefault: Story = { args: { settings: { ...settings, default_schedule: null } } }
