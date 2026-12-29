import { defineAsyncComponent, type Component } from 'vue'

// The step content and the settings panels of the board, by file name (`InboxBoardUnit.component`, `panelOfStop`). A new
// kind of step is one file in each folder. Content is drawn at once; a panel is loaded when it is first opened.
const contents = import.meta.glob<Component>('./nodes/*.vue', { eager: true, import: 'default' })
const panels = Object.fromEntries(Object.entries(import.meta.glob<Component>('./panels/*.vue', { import: 'default' }))
  .map(([path, load]) => [path, defineAsyncComponent(load)]))

export const boardContent = (name: string): Component | undefined => contents[`./nodes/${name}.vue`]
export const boardPanel = (name: string): Component | undefined => panels[`./panels/${name}.vue`]
