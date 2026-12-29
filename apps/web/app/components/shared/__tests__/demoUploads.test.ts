import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'
import { IMAGE_UPLOAD_LIMITS } from '@liwan/contracts'
import { IMAGE_ACCEPT, imageBody, imageProblem } from '../../../composables/imageUpload'

const labels = { empty: 'empty', upload: 'upload', help: 'help', delete: 'delete', deleteConfirm: 'confirm', confirm: 'yes', keep: 'keep' }
const field = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => Vue.h('input', { ...attrs, type: 'file' }) })
const options = (demo: boolean) => ({ stubs: { ...DEFAULT_STUBS, SharedFileField: field }, globals: { useMe: () => ({ me: Vue.ref({ platform: { is_demo: demo } }) }), useI18n: () => ({ t: (key: string) => key, n: (value: number) => String(value) }) } })

describe('app file controls in a demo', () => {
  it('leaves sample attachment downloads available and hides upload from a demo writer', async () => {
    const props = { attachments: [{ id: 1, name: 'Sample.pdf', url: '/api/v1/tasks/7/attachments/1/download' }], labels, canWrite: true, uploadFile: vi.fn(), deleteFile: vi.fn() }
    const path = resolve(import.meta.dirname, '../data/AttachmentList.vue')
    const demo = await renderShared(path, props, {}, options(true))
    expect(demo).toContain('/attachments/1/download')
    expect(demo).not.toContain('type="file"')
    const regular = await renderShared(path, props, {}, options(false))
    expect(regular).toContain('type="file"')
  })
  it('does not read or stage a demo image selection and displays why it is unavailable', async () => {
    const path = resolve(import.meta.dirname, '../form/ImageUploadField.vue')
    const modules = { '@liwan/contracts': { IMAGE_UPLOAD_LIMITS }, '@/composables/imageUpload': { IMAGE_ACCEPT, imageBody, imageProblem } }
    const config = { ...options(true), modules }
    const html = await renderShared(path, { modelValue: { kind: 'keep' }, stored: true, keys: 'image' }, {}, config)
    expect(html).not.toContain('type="file"')
    expect(html).toContain('errors.codes.demo_upload_disabled')
  })
})
