import { getRouterParam } from 'h3'
import { approveCompanyNote, noteId } from '../../../../utils/ai/memory'

export default defineEventHandler((event) => {
  assertSameSiteJson(event)
  return approveCompanyNote(event, noteId(getRouterParam(event, 'id')))
})
