import { forwardDemoAction } from '../../../utils/customer-commercial'

// The demo relay: start, resend, verify and status on the common host for the marketing site, quote inside a demo workspace.
// Never log or echo the body.
export default defineEventHandler(forwardDemoAction)
