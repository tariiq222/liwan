import { forwardHumanCheck } from '../../../utils/customer-commercial'

// Public, common host only, same origin: the Turnstile widget settings of the "find my workspace" page. The secret never travels.
export default defineEventHandler(forwardHumanCheck)
