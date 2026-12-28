import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { computed, defineComponent, onMounted, reactive, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import ActionModal from '@liwan/ui/app/components/shared/layout/ActionModal.vue'
import FormSection from '@liwan/ui/app/components/shared/layout/FormSection.vue'
import UnsavedChanges from '@liwan/ui/app/components/shared/form/UnsavedChanges.vue'
import type { ActionStep } from '@liwan/ui/app/composables/useActionSteps'
import { storyContext } from '../support/context'

const meta = {
  title: 'Shared/ActionModal',
  component: ActionModal,
  parameters: { layout: 'fullscreen', a11y: { test: 'error' } },
  args: { title: '' },
} satisfies Meta<typeof ActionModal>
export default meta
type Story = StoryObj<typeof meta>

export const Form: Story = {
  name: 'نموذج إنشاء',
  parameters: storyContext('apps/web/app/pages/tasks/new.vue:25'),
  render: () => ({
    components: { ActionModal },
    setup: () => ({ t: useI18n().t }),
    template: `<ActionModal :title="t('tasks.new')" back-to="/tasks">
      <div class="grid gap-5">
        <UFormField :label="t('tasks.newTitle')" name="name" required>
          <UInput class="w-full" />
        </UFormField>
        <UFormField :label="t('tasks.project')" name="project_id" required>
          <UInput class="w-full" />
        </UFormField>
      </div>
      <template #footer>
        <div class="flex w-full flex-wrap justify-end gap-2">
          <UButton color="neutral" variant="outline" type="button">{{ t('app.cancel') }}</UButton>
          <UButton type="button">{{ t('app.create') }}</UButton>
        </div>
      </template>
    </ActionModal>`,
  }),
}

// The Form template (DESIGN.md §5): the route-backed action modal, one UForm whose first child is
// the draft guard, a FormSection per group, and the actions in #footer. The modal lives on a route
// so that closing it navigates and SharedUnsavedChanges answers that navigation, as on /new routes.
export const FormTemplate: Story = {
  name: 'قالب النموذج',
  parameters: storyContext('apps/web/app/pages/settings/team/users/new.vue:145', 'قالب النموذج: نافذة الإجراء المرتبطة بالمسار، وأقسام النموذج، وحماية المسودة عند الإغلاق.'),
  render: () => ({
    setup() {
      const router = useRouter()
      const { t } = useI18n()
      const Form = defineComponent({
        components: { ActionModal, FormSection, UnsavedChanges },
        setup() {
          const state = reactive({ name: '', project: '' })
          const dirty = computed(() => Object.values(state).some(value => value.trim() !== ''))
          return { t, state, dirty }
        },
        template: `<ActionModal :title="t('tasks.new')" back-to="/tasks">
          <UForm :state="state" class="liwan-form grid gap-6">
            <UnsavedChanges :dirty="dirty" />
            <FormSection>
              <UFormField :label="t('tasks.newTitle')" name="name" required>
                <UInput v-model="state.name" class="w-full" />
              </UFormField>
            </FormSection>
            <FormSection :title="t('states.details')">
              <UFormField :label="t('tasks.project')" name="project" required>
                <UInput v-model="state.project" class="w-full" />
              </UFormField>
            </FormSection>
          </UForm>
          <template #footer>
            <div class="flex w-full flex-wrap justify-end gap-2">
              <UButton color="neutral" variant="outline" type="button">{{ t('app.cancel') }}</UButton>
              <UButton type="button">{{ t('app.create') }}</UButton>
            </div>
          </template>
        </ActionModal>`,
      })
      if (router.hasRoute('story-form-template')) router.removeRoute('story-form-template')
      router.addRoute({ name: 'story-form-template', path: '/__story/form-template', component: Form })
      onMounted(() => router.push('/__story/form-template'))
      return {}
    },
    template: '<RouterView />',
  }),
}

export const CompactAction: Story = {
  name: 'إجراء سريع (md)',
  parameters: storyContext('apps/web/app/components/crm/opportunity/CrmOpportunityMoveSheet.vue:46', 'نافذة إجراء سريعة بالحجم المدمج (`size="md"`) بدون مسار، بعنصر عنوان `<h2>` لإجراء فوري فوق الصفحة.'),
  render: () => ({
    components: { ActionModal },
    setup() {
      const { t } = useI18n()
      const open = ref(true)
      const state = reactive({ name: '', priority: 'normal', description: '' })
      const dirty = computed(() => state.name.trim() !== '' || state.description.trim() !== '')
      const priorityItems = computed(() => [
        { value: 'normal', label: t('followUpTasks.priority.normal') },
        { value: 'high', label: t('followUpTasks.priority.high') },
      ])
      return { t, open, state, dirty, priorityItems }
    },
    template: `<div v-if="!open" class="p-6">
        <UButton type="button" @click="open = true">{{ t('followUpTasks.add') }}</UButton>
      </div>
      <ActionModal
        v-model:open="open"
        size="md"
        icon="i-lucide-list-plus"
        :title="t('followUpTasks.add')"
        :description="t('tasks.description')"
        :dirty="dirty"
      >
        <div class="grid gap-4">
          <UFormField :label="t('followUpTasks.name')" name="compact-name" required>
            <UInput v-model="state.name" class="w-full" />
          </UFormField>
          <UFormField :label="t('followUpTasks.priorityLabel')" name="compact-priority">
            <USelect v-model="state.priority" class="w-full" :items="priorityItems" />
          </UFormField>
          <UFormField :label="t('followUpTasks.description')" name="compact-description">
            <UTextarea v-model="state.description" :rows="3" class="w-full" />
          </UFormField>
        </div>
        <template #footer>
          <div class="flex w-full flex-wrap justify-end gap-2">
            <UButton color="neutral" variant="outline" type="button" @click="open = false">{{ t('app.cancel') }}</UButton>
            <UButton type="button" @click="open = false">{{ t('followUpTasks.submit') }}</UButton>
          </div>
        </template>
      </ActionModal>`,
  }),
}

export const MultiStepTop: Story = {
  name: 'متعدد الخطوات — أفقي',
  parameters: storyContext('apps/web/app/pages/projects/new.vue:57', 'نافذة متعددة الخطوات بشريط أفقي علوي (`UStepper`) لثلاث خطوات مع تذييل مُدار تلقائيًا (`managed-footer`) وتبديل تفاعلي بين الخطوات.'),
  render: () => ({
    components: { ActionModal, FormSection },
    setup() {
      const { t } = useI18n()
      const step = ref('details')
      const state = reactive({ name: '', manager: '', dateEnd: '', status: 'on_track' })
      const steps = computed<ActionStep[]>(() => [
        { id: 'details', title: t('projects.overview.title'), icon: 'i-lucide-file-text' },
        { id: 'schedule', title: t('projects.overview.deliveryMilestones'), icon: 'i-lucide-calendar' },
        { id: 'summary', title: t('projects.summaryPage.title'), icon: 'i-lucide-circle-check' },
      ])
      const statusItems = computed(() => [
        { value: 'on_track', label: t('projects.status.on_track') },
        { value: 'at_risk', label: t('projects.status.at_risk') },
        { value: 'on_hold', label: t('projects.status.on_hold') },
      ])
      return { t, step, state, steps, statusItems }
    },
    template: `<ActionModal
      v-model:step="step"
      icon="i-lucide-folder-plus"
      :title="t('projects.new')"
      :description="t('projects.description')"
      back-to="/projects"
      :steps="steps"
      :linear="false"
      managed-footer
      :submit-label="t('projects.create.createFinal')"
    >
      <template #step-details>
        <div class="grid gap-5">
          <UFormField :label="t('projects.newName')" name="wizard-name" required>
            <UInput v-model="state.name" class="w-full" />
          </UFormField>
          <UFormField :label="t('projects.columns.manager')" name="wizard-manager">
            <UInput v-model="state.manager" class="w-full" />
          </UFormField>
        </div>
      </template>
      <template #step-schedule>
        <div class="grid gap-5">
          <UFormField :label="t('projects.columns.dateEnd')" name="wizard-end-date">
            <UInput v-model="state.dateEnd" type="date" class="w-full" />
          </UFormField>
          <UFormField :label="t('projects.setStatus')" name="wizard-status">
            <USelect v-model="state.status" class="w-full" :items="statusItems" />
          </UFormField>
        </div>
      </template>
      <template #step-summary>
        <FormSection panel :title="t('projects.summaryPage.title')" :description="t('projects.create.defaultsHint')">
          <dl class="grid gap-4 text-sm sm:grid-cols-2">
            <div>
              <dt class="text-muted">{{ t('projects.newName') }}</dt>
              <dd class="mt-1 font-medium text-highlighted">{{ state.name || t('app.notAvailable') }}</dd>
            </div>
            <div>
              <dt class="text-muted">{{ t('projects.setStatus') }}</dt>
              <dd class="mt-1 font-medium text-highlighted">{{ t('projects.status.' + state.status) }}</dd>
            </div>
          </dl>
        </FormSection>
      </template>
    </ActionModal>`,
  }),
}

export const MultiStepRail: Story = {
  name: 'متعدد الخطوات — سكة جانبية (xl)',
  parameters: storyContext('apps/web/app/pages/finance/sales/invoices/new.vue:17', 'نافذة متعددة الخطوات بعرض `xl` وسكة جانبية رأسية (`step-layout="rail"`) لخمس خطوات مع خيار التخطي (`allow-skip`) وتذييل مُدار (`managed-footer`).'),
  render: () => ({
    components: { ActionModal, FormSection },
    setup() {
      const { t } = useI18n()
      const step = ref('apps')
      const state = reactive({
        companyName: '',
        email: '',
        pinProjects: true,
        pinTasks: true,
        branchMode: 'delegated',
        inviteName: '',
        inviteEmail: '',
        contactName: '',
        contactPhone: '',
      })
      const steps = computed<ActionStep[]>(() => [
        { id: 'company', title: t('setup.steps.company.title'), icon: 'i-lucide-building-2' },
        { id: 'apps', title: t('setup.steps.apps.title'), icon: 'i-lucide-layout-grid', optional: true },
        { id: 'access', title: t('setup.steps.access.title'), icon: 'i-lucide-shield' },
        { id: 'team', title: t('setup.steps.team.title'), icon: 'i-lucide-users', optional: true },
        { id: 'contacts', title: t('setup.steps.contacts.title'), icon: 'i-lucide-book-user' },
      ])
      const branchModeItems = computed(() => [
        { value: 'delegated', label: t('access.branches.delegated') },
        { value: 'isolated', label: t('access.branches.isolated') },
        { value: 'inherited', label: t('access.branches.inherited') },
      ])
      return { t, step, state, steps, branchModeItems }
    },
    template: `<ActionModal
      v-model:step="step"
      size="xl"
      step-layout="rail"
      icon="i-lucide-sliders-horizontal"
      :title="t('setup.title')"
      :description="t('setup.description')"
      back-to="/settings"
      :steps="steps"
      :linear="false"
      allow-skip
      managed-footer
      :submit-label="t('setup.header.completeLabel')"
    >
      <template #step-company>
        <FormSection panel :title="t('setup.steps.company.title')" :description="t('setup.steps.company.purpose')">
          <div class="grid gap-4">
            <UFormField :label="t('access.branches.create.name')" name="rail-company-name" required>
              <UInput v-model="state.companyName" class="w-full" />
            </UFormField>
            <UFormField :label="t('setup.contacts.emailLabel')" name="rail-company-email">
              <UInput v-model="state.email" type="email" dir="ltr" class="w-full" />
            </UFormField>
          </div>
        </FormSection>
      </template>
      <template #step-apps>
        <FormSection panel :title="t('setup.apps.includedTitle')" :description="t('setup.apps.pinHint')">
          <div class="grid gap-4">
            <div class="flex items-center justify-between gap-3">
              <div class="flex items-center gap-2">
                <span class="text-sm font-medium text-highlighted">{{ t('projects.title') }}</span>
                <UBadge color="neutral" variant="subtle" size="sm">{{ t('setup.apps.includedBadge') }}</UBadge>
              </div>
              <USwitch v-model="state.pinProjects" :aria-label="t('projects.title')" />
            </div>
            <div class="flex items-center justify-between gap-3">
              <div class="flex items-center gap-2">
                <span class="text-sm font-medium text-highlighted">{{ t('tasks.title') }}</span>
                <UBadge color="neutral" variant="subtle" size="sm">{{ t('setup.apps.includedBadge') }}</UBadge>
              </div>
              <USwitch v-model="state.pinTasks" :aria-label="t('tasks.title')" />
            </div>
          </div>
        </FormSection>
      </template>
      <template #step-access>
        <FormSection panel :title="t('setup.steps.access.title')" :description="t('setup.steps.access.purpose')">
          <UFormField :label="t('access.branches.mode')" name="rail-branch-mode">
            <USelect v-model="state.branchMode" class="w-full" :items="branchModeItems" />
          </UFormField>
        </FormSection>
      </template>
      <template #step-team>
        <FormSection panel :title="t('setup.team.inviteTitle')" :description="t('setup.steps.team.purpose')">
          <div class="grid gap-4 sm:grid-cols-2">
            <UFormField :label="t('access.users.name')" name="rail-invite-name">
              <UInput v-model="state.inviteName" class="w-full" />
            </UFormField>
            <UFormField :label="t('access.users.loginEmail')" name="rail-invite-email">
              <UInput v-model="state.inviteEmail" type="email" dir="ltr" class="w-full" />
            </UFormField>
          </div>
        </FormSection>
      </template>
      <template #step-contacts>
        <FormSection panel :title="t('setup.contacts.quickAddTitle')" :description="t('setup.steps.contacts.purpose')">
          <div class="grid gap-4 sm:grid-cols-2">
            <UFormField :label="t('setup.contacts.nameLabel')" name="rail-contact-name">
              <UInput v-model="state.contactName" class="w-full" />
            </UFormField>
            <UFormField :label="t('setup.contacts.phoneLabel')" name="rail-contact-phone">
              <UInput v-model="state.contactPhone" dir="ltr" class="w-full" />
            </UFormField>
          </div>
        </FormSection>
      </template>
    </ActionModal>`,
  }),
}
