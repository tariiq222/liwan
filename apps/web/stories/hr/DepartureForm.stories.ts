import type { Meta, StoryObj } from '@storybook/vue3-vite'
import DepartureForm from '../../app/components/hr/DepartureForm.vue'
import PageContainer from '@liwan/ui/app/components/shared/layout/PageContainer.vue'
import { storyContext } from '../support/context'
import { departure } from './lifecycle/fixtures'

const meta = {
  title: 'HR/DepartureForm',
  component: DepartureForm,
  parameters: { layout: 'fullscreen' },
  args: { departure: { employee: departure.employee, active: true, departure_date: null, reason: null, description: null }, backTo: '/hr/employees/2' },
} satisfies Meta<typeof DepartureForm>
export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {
  parameters: storyContext('apps/web/app/pages/hr/employees/[employeeId]/departure.vue:26'),
  render: args => ({ components: { DepartureForm, PageContainer }, setup: () => ({ args }), template: '<main class="liwan-shell-main"><PageContainer><DepartureForm v-bind="args" /></PageContainer></main>' }),
}

export const Editing: Story = { name: 'تعديل سجل', args: { departure: { employee: departure.employee, active: departure.active, departure_date: departure.departure_date, reason: departure.reason, description: departure.description } } }
