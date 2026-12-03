<script setup lang="ts">
// A page outside the shell's chrome (Tasmim Plan 4). `card` centres one card on the page
// surface (sign-in, invitations, the error page) and is the page's <main>. `print` is a
// document that sits in the shell's <main> on screen and prints black on white without
// the shell (packages/ui/app/assets/css/components.css, @media print); its `footer` (print and back
// actions) is not printed. The card's `#header` slot replaces the title heading when the page
// needs more than a title (a logo and a sentence); the slot's owner then draws the `<h1>`.
// `width` sets the on-screen width of a `print` page: `detail` for a document of its own
// (68rem, centred), `list` inside a frame whose tabs and band span the page (the project charter).
// `cardWidth` sets the centred card width when `variant="card"`: `md` (`max-w-md`, default) or
// `lg` (`max-w-xl`) for wider multi-field forms.
// `variant="split"` is the public auth and signup page (DESIGN.md §1): the ink brand half (Sadu pattern at low opacity, the
// inverted wordmark, `headline` and `lead`, the `brand-extra` slot and a footer) beside a white form half with a
// comfortable-width column, a top bar (`topbar-start`, `topbar-end`), an optional `steps` indicator at position `step`
// (labelled by `stepLabel`), the form `title` and `subtitle`. It is one column on narrow screens, where only the
// headline stays on the brand half. The page's `<h1>` is focusable through the exposed `focusHeading()`.
// `surface="brand"` fills the `card` page with the ink brand surface (sign-in only, DESIGN.md §1) and
// draws the `brand` slot (the white logo) on it above the card; the card itself stays on the default surface.
const props = withDefaults(defineProps<{
  variant?: 'card' | 'print' | 'split'
  title?: string
  subtitle?: string
  headline?: string
  lead?: string
  step?: number
  steps?: number
  stepLabel?: string
  width?: 'detail' | 'list'
  surface?: 'default' | 'brand'
  cardWidth?: 'md' | 'lg'
}>(), {
  variant: 'card',
  width: 'detail',
  surface: 'default',
  cardWidth: 'md',
})
const { t } = useI18n()
const heading = ref<HTMLHeadingElement>()
defineExpose({ focusHeading: () => heading.value?.focus() })
</script>

<template>
  <main v-if="props.variant === 'split'" data-template="standalone-page" data-variant="split" class="grid min-h-svh bg-default lg:grid-cols-2">
    <aside data-slot="brand-half" class="relative flex flex-col gap-8 overflow-hidden bg-(--liwan-brand-surface) px-6 py-8 text-white lg:px-16 lg:py-14">
      <span aria-hidden="true" class="liwan-auth-pattern" />
      <SharedBrandWordmark size="xl" inverted class="relative" data-testid="auth-brand" />
      <div class="relative my-auto grid gap-4">
        <p v-if="props.headline" class="font-display text-2xl font-bold leading-snug lg:text-4xl">{{ props.headline }}</p>
        <p v-if="props.lead" class="max-w-md text-base text-white/80 lg:text-lg">{{ props.lead }}</p>
        <div v-if="$slots['brand-extra']" class="mt-4 hidden lg:block"><slot name="brand-extra" /></div>
      </div>
      <p class="relative hidden justify-between gap-2 text-sm text-white/60 lg:flex">
        <slot name="brand-footer"><span>{{ t('auth.dataInKingdom') }}</span></slot>
        <span>© {{ t('brand.name') }}</span>
      </p>
    </aside>
    <div class="flex min-w-0 flex-col px-6 py-6 lg:px-16 lg:py-10">
      <div class="flex min-h-10 items-center justify-between gap-4 text-sm text-muted">
        <div><slot name="topbar-start" /></div>
        <div><slot name="topbar-end" /></div>
      </div>
      <div class="mx-auto my-auto grid w-full max-w-[560px] gap-6 py-8">
        <div
          v-if="props.steps && props.step" role="progressbar" :aria-label="props.stepLabel" :aria-valuenow="props.step" aria-valuemin="1"
          :aria-valuemax="props.steps" class="flex gap-2"
        >
          <span v-for="index in props.steps" :key="index" class="h-1 flex-1 rounded-full" :class="index <= props.step ? 'bg-primary' : 'bg-accented'" />
        </div>
        <header class="grid gap-2">
          <h1 ref="heading" tabindex="-1" class="font-display text-3xl font-bold text-highlighted outline-none">{{ props.title }}</h1>
          <p v-if="props.subtitle" class="text-base text-muted">{{ props.subtitle }}</p>
        </header>
        <slot />
      </div>
    </div>
  </main>
  <main
    v-else-if="props.variant === 'card'"
    data-template="standalone-page"
    data-variant="card"
    :data-surface="props.surface"
    class="grid min-h-svh place-items-center p-4 md:p-10"
    :class="props.surface === 'brand' ? 'bg-(--liwan-brand-surface)' : 'bg-(--liwan-canvas)'"
  >
    <div class="grid w-full justify-items-center gap-6" :class="props.cardWidth === 'lg' ? 'max-w-xl' : 'max-w-md'">
      <slot v-if="props.surface === 'brand'" name="brand" />
      <UCard class="w-full">
        <template v-if="props.title || $slots.header" #header>
          <slot name="header">
            <h1 class="font-display text-center text-2xl font-bold text-highlighted">{{ props.title }}</h1>
          </slot>
        </template>
        <slot />
        <template v-if="$slots.footer" #footer>
          <slot name="footer" />
        </template>
      </UCard>
    </div>
  </main>
  <article v-else :class="['liwan-print grid w-full min-w-0 gap-6', props.width === 'detail' && 'mx-auto max-w-[68rem]']" data-template="standalone-page" data-variant="print">
    <h1 v-if="props.title" class="font-display text-2xl font-bold text-highlighted">{{ props.title }}</h1>
    <slot />
    <footer v-if="$slots.footer" class="liwan-print-hide flex flex-wrap items-center justify-end gap-2">
      <slot name="footer" />
    </footer>
  </article>
</template>
