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
// `surface="brand"` fills the `card` page with the ink brand surface (sign-in only, DESIGN.md §1) and
// draws the `brand` slot (the white logo) on it above the card; the card itself stays on the default surface.
const props = withDefaults(defineProps<{
  variant?: 'card' | 'print'
  title?: string
  width?: 'detail' | 'list'
  surface?: 'default' | 'brand'
  cardWidth?: 'md' | 'lg'
}>(), {
  variant: 'card',
  width: 'detail',
  surface: 'default',
  cardWidth: 'md',
})
</script>

<template>
  <main
    v-if="props.variant === 'card'"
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
