<script setup lang="ts">
import type { SalesSignatureMethod, SalesSignatureMethods } from '@liwan/contracts'
import { pngBase64 } from '@/composables/sales/salesQuote'
import { INK } from '@/utils/liwanPalette'

// The box a customer draws a signature in, with a finger, a pen or a mouse. Without a pointer, the button writes the
// signer's typed name into the same box in an italic hand; editing the name afterwards removes that typed signature,
// a drawn one stays. The model is the drawing as a base64 PNG (dark ink on a transparent ground, no `data:` prefix)
// once a real stroke (>= 12px) ends or the name is written, and null while the box is empty. `method` says which of the
// two made the current signature (drawing over a typed name makes it drawn; typing replaces a drawing), and the name
// button is absent when the sender only accepts a drawn signature. The ink is the brand ink in every theme:
// the PNG is shown on a white box and printed on white paper, so a light dark-theme text colour would vanish there.
// The canvas is a fixed 480 x 200 so the picture stays small while offering generous height on phones.
const props = withDefaults(defineProps<{ disabled?: boolean; signerName?: string; methods?: SalesSignatureMethods }>(), { methods: 'draw_or_type' })
const model = defineModel<string | null>({ default: null })
const method = defineModel<SalesSignatureMethod | null>('method', { default: null })
const { t } = useI18n()
const WIDTH = 480
const HEIGHT = 200
const STROKE = 2.5
const MIN_STROKE_DISTANCE = 12
const TYPED_PADDING = 24
const TYPED_SIZE_MAX = 64
const TYPED_SIZE_MIN = 20
const typedFont = (size: number) => `italic 600 ${size}px "IBM Plex Sans Arabic", cursive`
const ARABIC = /\p{Script=Arabic}/u
const canvas = useTemplateRef<HTMLCanvasElement>('canvas')
let last: { x: number; y: number } | null = null
let strokeDistance = 0
let bufferedPoints: { x: number; y: number }[] = []
const hintId = useId()
const typedName = computed(() => (props.signerName ?? '').trim())

const context = () => canvas.value?.getContext('2d') ?? null

onMounted(() => {
  const ctx = context()
  if (!ctx || !canvas.value) return
  ctx.lineWidth = STROKE
  ctx.lineCap = 'round'
  ctx.lineJoin = 'round'
  ctx.strokeStyle = INK
})

function point(event: PointerEvent) {
  const rect = canvas.value!.getBoundingClientRect()
  return { x: (event.clientX - rect.left) * WIDTH / rect.width, y: (event.clientY - rect.top) * HEIGHT / rect.height }
}

function line(from: { x: number; y: number }, to: { x: number; y: number }) {
  const ctx = context()
  if (!ctx) return
  ctx.beginPath()
  ctx.moveTo(from.x, from.y)
  ctx.lineTo(to.x, to.y)
  ctx.stroke()
}

function start(event: PointerEvent) {
  // One finger or the main mouse button: a second touch or a right click does not draw.
  if (props.disabled || !event.isPrimary || (event.pointerType === 'mouse' && event.button !== 0)) return
  canvas.value!.setPointerCapture(event.pointerId)
  last = point(event)
  strokeDistance = 0
  bufferedPoints = [last]
}

function move(event: PointerEvent) {
  if (!last) return
  const next = point(event)
  const previousDistance = strokeDistance
  strokeDistance += Math.hypot(next.x - last.x, next.y - last.y)
  if (strokeDistance < MIN_STROKE_DISTANCE) {
    // Buffer until the pointer actually draws a stroke so accidental taps never leave stray ink on the canvas.
    bufferedPoints.push(next)
    last = next
    return
  }
  if (previousDistance < MIN_STROKE_DISTANCE && bufferedPoints.length) {
    for (let index = 0; index < bufferedPoints.length - 1; index += 1) {
      line(bufferedPoints[index]!, bufferedPoints[index + 1]!)
    }
    line(bufferedPoints[bufferedPoints.length - 1]!, next)
    bufferedPoints = []
  } else {
    line(last, next)
  }
  last = next
}

function end() {
  if (!last) return
  const moved = strokeDistance
  last = null
  strokeDistance = 0
  bufferedPoints = []
  if (moved < MIN_STROKE_DISTANCE) return
  method.value = 'drawn'
  model.value = pngBase64(canvas.value!.toDataURL('image/png'))
}

/** Writes the signer's name across the box, as large as fits, replacing whatever is drawn. */
async function signWithName() {
  const ctx = context()
  const name = typedName.value
  if (!ctx || !name || props.disabled) return
  await document.fonts?.load(typedFont(TYPED_SIZE_MAX), name)
  // The name was edited while the font loaded: this picture would say the old one.
  if (typedName.value !== name) return
  ctx.clearRect(0, 0, WIDTH, HEIGHT)
  let size = TYPED_SIZE_MAX
  ctx.font = typedFont(size)
  while (size > TYPED_SIZE_MIN && ctx.measureText(name).width > WIDTH - 2 * TYPED_PADDING) {
    size -= 2
    ctx.font = typedFont(size)
  }
  ctx.direction = ARABIC.test(name) ? 'rtl' : 'ltr'
  ctx.textAlign = 'center'
  ctx.textBaseline = 'middle'
  ctx.fillStyle = INK
  ctx.fillText(name, WIDTH / 2, HEIGHT / 2, WIDTH - 2 * TYPED_PADDING)
  method.value = 'typed'
  model.value = pngBase64(canvas.value!.toDataURL('image/png'))
}

function clear() {
  context()?.clearRect(0, 0, WIDTH, HEIGHT)
  method.value = null
  model.value = null
}

watch(typedName, () => { if (method.value === 'typed') clear() })
// A sender that takes a drawn signature only cannot take a typed one that was made before.
watch(() => props.methods, methods => { if (methods === 'draw' && method.value === 'typed') clear() })
</script>

<template>
  <div class="grid gap-2">
    <div class="relative">
      <canvas
        ref="canvas"
        :width="WIDTH"
        :height="HEIGHT"
        tabindex="-1"
        role="img"
        :aria-label="t('sales.quote.signatureLabel')"
        :aria-describedby="hintId"
        class="block aspect-[12/5] min-h-40 w-full touch-none rounded-control bg-white ring ring-default"
        :class="props.disabled ? 'opacity-60' : 'cursor-crosshair'"
        data-testid="quote-signature-pad"
        @pointerdown="start"
        @pointermove="move"
        @pointerup="end"
        @pointercancel="end"
      />
      <div v-if="!model" class="pointer-events-none absolute inset-0 flex flex-col items-center justify-end px-6 pb-5" aria-hidden="true" data-testid="quote-signature-cue">
        <span class="mb-2 text-xs text-(--liwan-brand-surface)/50">{{ t('sales.quote.signatureCue') }}</span>
        <div class="w-full border-b border-dashed border-(--liwan-brand-surface)/25" />
      </div>
    </div>
    <p class="sr-only" role="status" aria-live="polite" data-testid="quote-signature-state">{{ model ? t('sales.quote.signatureSigned') : t('sales.quote.signatureEmpty') }}</p>
    <div class="flex flex-wrap items-center justify-between gap-2">
      <p :id="hintId" class="text-xs text-muted">{{ t(props.methods === 'draw' ? 'sales.quote.signatureHintDraw' : 'sales.quote.signatureHint') }}</p>
      <div class="flex flex-wrap gap-2">
        <UButton v-if="props.methods === 'draw_or_type'" type="button" color="neutral" variant="outline" size="sm" icon="i-lucide-signature" class="pointer-coarse:min-h-11" :disabled="props.disabled || !typedName" :label="t('sales.quote.signatureTyped')" :aria-describedby="hintId" data-testid="quote-signature-typed" @click="signWithName" />
        <UButton type="button" color="neutral" variant="ghost" size="sm" icon="i-lucide-eraser" class="pointer-coarse:min-h-11" :disabled="props.disabled || !model" :label="t('sales.quote.signatureClear')" data-testid="quote-signature-clear" @click="clear" />
      </div>
    </div>
  </div>
</template>
