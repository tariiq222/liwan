import { describe, expect, it } from 'vitest'
import { filterPaletteItems, paletteIndexText, paletteSearchTerm } from '../paletteSearch'

// The palette indexes folded text and searches a folded term without ever mutating the user's input.
describe('palette fold', () => {
  it('folds every indexed field, so the stored spelling is the loose one', () => {
    expect(paletteIndexText({ label: 'إعدادات الشركة' }, 'label')).toBe('اعدادات الشركه')
    expect(paletteIndexText({ label: 'مهمة متأخرة' }, ['label'])).toBe('مهمه متاخره')
  })

  it('indexes a non-string field as empty instead of the string "undefined"', () => {
    expect(paletteIndexText({ description: null }, 'description')).toBe('')
    expect(paletteIndexText({}, 'description')).toBe('')
  })

  it('folds the typed term exactly like the index it is matched against', () => {
    expect(paletteSearchTerm('اعدادات')).toBe(paletteIndexText({ label: 'إعدادات' }, 'label'))
    expect(paletteSearchTerm('مهمه')).toBe(paletteIndexText({ label: 'مهمة' }, 'label'))
    // A term Fuse would otherwise miss: the correct spelling, unchanged by the user.
    expect(paletteSearchTerm('مهمة')).toBe(paletteIndexText({ label: 'مهمة' }, 'label'))
  })

  it('filters items across Arabic spelling variants and Latin case without modifying the raw term', () => {
    const items = [
      { id: '1', label: 'إعدادات الشركة' },
      { id: '2', label: 'مهمة جديدة', suffix: 'المشاريع' },
      { id: '3', label: 'أحمد العيسى', description: 'HR Manager' },
    ]
    expect(filterPaletteItems('اعدادات', items).map(i => i.id)).toEqual(['1'])
    expect(filterPaletteItems('مهمة', items).map(i => i.id)).toEqual(['2'])
    expect(filterPaletteItems('مهمه مشاريع', items).map(i => i.id)).toEqual(['2'])
    expect(filterPaletteItems('أحمد', items).map(i => i.id)).toEqual(['3'])
    expect(filterPaletteItems('احمد العيسي', items).map(i => i.id)).toEqual(['3'])
    expect(filterPaletteItems('HR', items).map(i => i.id)).toEqual(['3'])
    expect(filterPaletteItems('   ', items).map(i => i.id)).toEqual(['1', '2', '3'])
  })
})
