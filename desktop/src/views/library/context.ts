import type { InjectionKey } from 'vue'

import type { useLibraryController } from './useLibraryController'

export type LibraryController = ReturnType<typeof useLibraryController>
export const LIBRARY_CONTEXT: InjectionKey<LibraryController> = Symbol('library')
