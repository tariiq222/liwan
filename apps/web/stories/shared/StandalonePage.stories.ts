import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { useI18n } from 'vue-i18n'
import AppSidebar from '../../app/components/shell/AppSidebar.vue'
import ShellFrame from '@liwan/ui/app/components/shell/ShellFrame.vue'
import AppTopBar from '../../app/components/shell/AppTopBar.vue'
import BrandWordmark from '@liwan/ui/app/components/shared/layout/BrandWordmark.vue'
import StandalonePage from '@liwan/ui/app/components/shared/layout/StandalonePage.vue'
import { __getRouter } from '../../.storybook/nuxt-shims'
import { shellHandlers } from '../handlers/shell'
import { storyContext } from '../support/context'

const meta = {
  title: 'Shared/StandalonePage',
  component: StandalonePage,
  parameters: {
    layout: 'fullscreen',
    a11y: { test: 'error' },
    ...storyContext('unused', 'صفحة خارج إطار التطبيق: `card` بطاقة في وسط الصفحة (الدخول، الدعوة، صفحة الخطأ)، و`print` وثيقة تُطبع أسود على أبيض بلا إطار التطبيق، وتذييلها لا يُطبع.'),
  },
  args: { variant: 'card' },
} satisfies Meta<typeof StandalonePage>
export default meta
type Story = StoryObj<typeof meta>

const DOCUMENT = `
  <dl class="grid gap-3 sm:grid-cols-2">
    <div class="grid gap-1 rounded-control p-3 ring ring-default"><dt class="text-xs text-muted">{{ t('meetingMinutesForm.date') }}</dt><dd dir="ltr" class="text-highlighted">2026-10-05</dd></div>
    <div class="grid gap-1 rounded-control p-3 ring ring-default"><dt class="text-xs text-muted">{{ t('meetingMinutesForm.chairperson') }}</dt><dd class="text-highlighted">سارة القحطاني</dd></div>
  </dl>
  <p class="text-sm leading-7 text-default">اطّلع المجتمعون على خطة الربع الرابع، واتفقوا على مراجعة الميزانية قبل نهاية الشهر وتوزيع المهام على الفرق.</p>
  <template #footer>
    <UButton color="neutral" variant="outline" :label="t('app.back')" />
    <UButton icon="i-lucide-printer" :label="t('meetingMinutesForm.print')" />
  </template>`

export const Card: Story = {
  name: 'بطاقة',
  render: () => ({
    components: { StandalonePage },
    setup: () => ({ t: useI18n().t }),
    template: `<StandalonePage :title="t('auth.signIn')">
      <form class="grid gap-4" @submit.prevent>
        <UFormField :label="t('auth.username')" name="login"><UInput id="story-login" class="w-full" dir="ltr" autocomplete="username" /></UFormField>
        <UFormField :label="t('auth.password')" name="password"><UInput id="story-password" type="password" class="w-full" dir="ltr" autocomplete="current-password" /></UFormField>
        <UButton type="submit" class="w-full justify-center" :label="t('auth.signIn')" />
      </form>
    </StandalonePage>`,
  }),
}

export const WideCard: Story = {
  name: 'بطاقة عريضة',
  parameters: storyContext('unused', 'بطاقة أوسع (`cardWidth="lg"`, `max-w-xl`) لنماذج التسجيل والدفع متعددة الحقول على خلفية الكانفس.'),
  render: () => ({
    components: { StandalonePage },
    setup: () => ({ t: useI18n().t }),
    template: `<StandalonePage :title="t('auth.signIn')" card-width="lg">
      <form class="grid gap-4" @submit.prevent>
        <UFormField :label="t('auth.username')" name="login"><UInput id="story-wide-login" class="w-full" dir="ltr" autocomplete="username" /></UFormField>
        <UFormField :label="t('auth.password')" name="password"><UInput id="story-wide-password" type="password" class="w-full" dir="ltr" autocomplete="current-password" /></UFormField>
        <UButton type="submit" class="w-full justify-center" :label="t('auth.signIn')" />
      </form>
    </StandalonePage>`,
  }),
}

export const WithBrandHeader: Story = {
  name: 'بطاقة برأس الهوية',
  args: { variant: 'card' },
  render: args => ({
    components: { StandalonePage },
    setup: () => ({ args, t: useI18n().t }),
    template: `<StandalonePage v-bind="args">
      <template #header>
        <div class="flex flex-col items-center text-center">
          <span class="mb-3 grid size-12 place-items-center rounded-card bg-primary text-lg font-bold text-primary-foreground">ن</span>
          <h1 class="font-display text-2xl font-bold text-highlighted">{{ t('app.productName') }}</h1>
          <p class="text-sm text-muted">{{ t('auth.signInToContinue') }}</p>
        </div>
      </template>
      <p class="text-sm text-muted">{{ t('auth.username') }}</p>
    </StandalonePage>`,
  }),
}

export const BrandSurface: Story = {
  name: 'بطاقة على سطح الهوية',
  parameters: storyContext('unused', 'سطح الحبر الكامل خارج التطبيق (صفحة الدخول)، الشعار الأبيض عليه فوق بطاقة تتبع المظهر.'),
  render: () => ({
    components: { StandalonePage, BrandWordmark },
    setup: () => ({ t: useI18n().t }),
    template: `<StandalonePage surface="brand">
      <template #brand><BrandWordmark size="xl" inverted /></template>
      <template #header>
        <div class="flex flex-col items-center text-center">
          <h1 class="font-display text-2xl font-bold text-highlighted">{{ t('app.productName') }}</h1>
          <p class="text-sm text-muted">{{ t('auth.signInToContinue') }}</p>
        </div>
      </template>
      <form class="grid gap-4" @submit.prevent>
        <UFormField :label="t('auth.username')" name="login"><UInput id="story-brand-login" class="w-full" dir="ltr" autocomplete="username" /></UFormField>
        <UButton type="submit" class="w-full justify-center" :label="t('auth.signIn')" />
      </form>
    </StandalonePage>`,
  }),
}

export const Split: Story = {
  name: 'تقسيم: الهوية والنموذج',
  parameters: storyContext('unused', 'صفحة الدخول والتسجيل العامة: نصف حبر بنقش السدو والشعار والعنوان وملخّص ما تشمله التجربة، ونصف أبيض بالنموذج بعرض مريح ومؤشر الخطوات. عمود واحد على الجوال.'),
  render: () => ({
    components: { StandalonePage },
    setup: () => ({ t: useI18n().t }),
    template: `<StandalonePage variant="split" :headline="t('auth.brandHeadline')" :lead="t('signup.trial', { days: 14 }, 14)" :title="t('signup.headings.details')" :subtitle="t('signup.subtitles.details')" :step="1" :steps="3" :step-label="t('signup.steps.label', { step: 1, total: 3 })">
      <template #brand-extra><p class="max-w-md rounded-card bg-white/6 p-6 ring ring-white/12">{{ t('signup.summary.title') }}</p></template>
      <template #topbar-start><UButton to="/find-workspace" color="neutral" variant="link" class="px-0" :label="t('signup.alreadyHaveWorkspace')" /></template>
      <form class="grid gap-5" @submit.prevent>
        <UFormField :label="t('signup.companyName')" name="company"><UInput id="story-split-company" size="xl" class="w-full" autocomplete="organization" /></UFormField>
        <UFormField :label="t('signup.email')" name="email"><UInput id="story-split-email" size="xl" class="w-full" dir="ltr" autocomplete="email" /></UFormField>
        <UButton type="submit" size="xl" class="w-full justify-center" :label="t('signup.offer.begin')" />
      </form>
    </StandalonePage>`,
  }),
}

export const Print: Story = {
  name: 'وثيقة للطباعة',
  render: () => ({
    components: { StandalonePage },
    setup: () => ({ t: useI18n().t }),
    template: `<main class="liwan-shell-main"><StandalonePage variant="print" :title="t('meetingMinutesForm.documentTitle')">${DOCUMENT}</StandalonePage></main>`,
  }),
}

export const PrintInShell: Story = {
  name: 'وثيقة للطباعة داخل الإطار',
  parameters: { msw: { handlers: { api: shellHandlers } } },
  loaders: [async () => { await __getRouter()!.replace('/tasks'); return {} }],
  render: () => ({
    components: { AppSidebar, ShellFrame, AppTopBar, StandalonePage },
    setup: () => ({ t: useI18n().t }),
    template: `<ShellFrame>
      <template #topbar><AppTopBar /></template>
      <template #sidebar><AppSidebar /></template>
      <main class="liwan-shell-main" data-testid="shell-main"><StandalonePage variant="print" :title="t('meetingMinutesForm.documentTitle')">${DOCUMENT}</StandalonePage></main>
    </ShellFrame>`,
  }),
}
