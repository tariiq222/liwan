import { defineEventHandler } from 'h3'
import { useRuntimeConfig } from 'nitropack/runtime'
import type { PlatformCenterRuntimeConfig } from '../../utils/platformCenter/config'
import { handlePlatformCenter } from '../../utils/platformCenter/gate'

// The browser's one door to the Platform API of the control plane (docs: vendor/web-layer/README.md). Every rule is in the gate.
export default defineEventHandler(event => handlePlatformCenter(event, useRuntimeConfig(event) as PlatformCenterRuntimeConfig))
