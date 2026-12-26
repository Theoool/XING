import type { InjectionKey } from 'vue'

import type { useDiscoverController } from './useDiscoverController'

export type DiscoverController = ReturnType<typeof useDiscoverController>
export const DISCOVER_CONTEXT: InjectionKey<DiscoverController> = Symbol('discover')
