import { defineEventHandler } from 'h3'
import { handleSupportIssue } from '../../../utils/supportBroker/issue'
import { currentSupportRuntime } from '../../../utils/supportBroker/runtime'

export default defineEventHandler(event => handleSupportIssue(event, currentSupportRuntime()))
