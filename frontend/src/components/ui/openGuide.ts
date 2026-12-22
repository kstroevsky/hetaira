import { createContext } from 'react'

/** Opens «Как читать»; without a provider the link is not shown. */
export const OpenGuideContext = createContext<(() => void) | null>(null)
