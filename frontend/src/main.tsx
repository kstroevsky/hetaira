import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'

import App from './App'
import { attachIdbQueryCachePersistence, hydrateQueryCacheFromIdb } from './api/idbCache'
import { attachPrefetchInvalidationGuard } from './api/queryOptions'
import './styles.css'
import './styles/fonts.css'
import './styles/tokens.css'
import './styles/primitives.css'
import './styles/shell.css'
import './styles/visualizations.css'
import './styles/legacy-bridge.css'
import './styles/overview.css'
import './styles/views.css'
import './styles/methods.css'
import './styles/search.css'
import './styles/corpora.css'
import './styles/dialogs.css'
import './styles/skeleton.css'

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 5 * 60_000,
      gcTime: 30 * 60_000,
      refetchOnWindowFocus: false,
      retry: 1,
    },
  },
})

attachPrefetchInvalidationGuard(queryClient)
attachIdbQueryCachePersistence(queryClient)
void hydrateQueryCacheFromIdb(queryClient)

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <App />
    </QueryClientProvider>
  </StrictMode>,
)
