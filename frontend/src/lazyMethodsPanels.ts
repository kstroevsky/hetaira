import { type ComponentType, createElement, lazy, useContext } from 'react'

import { LazyRetryContext } from './components/ui/LazyViewBoundary'

/**
 * Methods-hub lazy panels live here so `MethodsHubView` does not import `lazyViews`,
 * which already lazy-loads `MethodsHubView` and would otherwise form a cycle.
 */
function retryableLazy<TProps extends object>(
  factory: () => Promise<{ default: ComponentType<TProps> }>,
): ComponentType<TProps> {
  let failedAtNonce: number | null = null
  const makeLazy = (nonce: number) =>
    lazy(async () => {
      try {
        return await factory()
      } catch (err) {
        failedAtNonce = nonce
        throw err
      }
    })
  let activeNonce = 0
  let Inner = makeLazy(activeNonce)
  return function RetryableLazy(props: TProps) {
    const retryNonce = useContext(LazyRetryContext)
    if (failedAtNonce !== null && retryNonce !== failedAtNonce && retryNonce !== activeNonce) {
      failedAtNonce = null
      activeNonce = retryNonce
      Inner = makeLazy(retryNonce)
    }
    return createElement(Inner, props)
  }
}

function lazyNamed<TProps extends object, TKey extends string>(
  loader: () => Promise<Record<TKey, ComponentType<TProps>>>,
  exportName: TKey,
) {
  return retryableLazy<TProps>(async () => {
    const mod = await loader()
    return { default: mod[exportName] }
  })
}

const loadExperimentalLabWorkbench = () => import('./components/ExperimentalLabWorkbench')
const loadCommunityFrontierPanels = () => import('./components/CommunityFrontierPanels')

export const LazyExperimentalLabWorkbench = lazyNamed(
  loadExperimentalLabWorkbench,
  'ExperimentalLabWorkbench',
)
export const LazyCommunityFrontierPanels = lazyNamed(
  loadCommunityFrontierPanels,
  'CommunityFrontierPanels',
)
