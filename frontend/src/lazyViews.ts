import { type ComponentType, createElement, lazy, useContext } from 'react'

import { LazyRetryContext } from './components/ui/LazyViewBoundary'

/**
 * Wraps `React.lazy` so a rejected dynamic import (e.g. transient offline error or stale chunk)
 * surfaces cleanly to `LazyViewBoundary` once, and creates a fresh `React.lazy` wrapper ONLY
 * when `LazyViewBoundary` advances `LazyRetryContext` (explicit user retry or tab revisit).
 */
export function retryableLazy<TProps extends object>(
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

// Primary secondary-tab views (lazy-loaded on first navigation or hover-intent prefetch)
const loadRelationshipAtlas = () => import('./components/RelationshipAtlasView')
const loadIdeaHistory = () => import('./components/IdeaHistoryView')
const loadSavedStudies = () => import('./components/studies/SavedStudiesView')
const loadMethodsHub = () => import('./components/MethodsHubView')
const loadGuide = () => import('./components/guide/HowToReadView')
const loadOwnerPlan = () => import('./components/OwnerPlanPanel')

// Secondary analytical method workbenches (~494 KB source kept out of initial landing bundle)
const loadAnnotation = () => import('./components/AnnotationWorkbench')
const loadCapabilities = () => import('./components/CapabilitiesWorkbench')
const loadConversationGraph = () => import('./components/ConversationGraphWorkbench')
const loadLinguistic = () => import('./components/LinguisticWorkbench')
const loadReasoningGraph = () => import('./components/ReasoningGraphWorkbench')
const loadRecoveryLab = () => import('./components/RecoveryLabWorkbench')
const loadSemanticState = () => import('./components/SemanticStateWorkbench')
const loadSemanticIdentity = () => import('./components/SemanticIdentityWorkbench')
const loadStanceTrajectory = () => import('./components/StanceTrajectoryWorkbench')
const loadOutcome = () => import('./components/OutcomeWorkbench')
const loadKnowledgeFlow = () => import('./components/KnowledgeFlowWorkbench')
const loadNetworkSequence = () => import('./components/NetworkSequenceWorkbench')
const loadStatisticalSynthesis = () => import('./components/StatisticalSynthesisWorkbench')
const loadExperimentalDynamics = () => import('./components/ExperimentalDynamicsWorkbench')
const loadInteractionDynamics = () => import('./components/InteractionDynamicsWorkbench')
const loadHowWeSpeak = () => import('./components/HowWeSpeak')
const loadParticipantProfileSections = () => import('./components/ParticipantProfileSections')
const loadChallengePacketPanel = () => import('./components/ChallengePacketPanel')
const loadExperimentalLabWorkbench = () => import('./components/ExperimentalLabWorkbench')
const loadCommunityFrontierPanels = () => import('./components/CommunityFrontierPanels')

export const LazyRelationshipAtlasView = lazyNamed(loadRelationshipAtlas, 'RelationshipAtlasView')
export const LazyIdeaHistoryView = lazyNamed(loadIdeaHistory, 'IdeaHistoryView')
export const LazySavedInvestigationsView = lazyNamed(loadSavedStudies, 'SavedInvestigationsView')
export const LazyMethodsHubView = lazyNamed(loadMethodsHub, 'MethodsHubView')
export const LazyHowToReadView = lazyNamed(loadGuide, 'HowToReadView')
export const LazyOwnerPlanPanel = lazyNamed(loadOwnerPlan, 'OwnerPlanPanel')

export const LazyAnnotationWorkbench = lazyNamed(loadAnnotation, 'AnnotationWorkbench')
export const LazyCapabilitiesWorkbench = lazyNamed(loadCapabilities, 'CapabilitiesWorkbench')
export const LazyConversationGraphWorkbench = lazyNamed(
  loadConversationGraph,
  'ConversationGraphWorkbench',
)
export const LazyLinguisticWorkbench = lazyNamed(loadLinguistic, 'LinguisticWorkbench')
export const LazyReasoningGraphWorkbench = lazyNamed(loadReasoningGraph, 'ReasoningGraphWorkbench')
export const LazyRecoveryLabWorkbench = lazyNamed(loadRecoveryLab, 'RecoveryLabWorkbench')
export const LazySemanticStateWorkbench = lazyNamed(loadSemanticState, 'SemanticStateWorkbench')
export const LazySemanticIdentityWorkbench = lazyNamed(
  loadSemanticIdentity,
  'SemanticIdentityWorkbench',
)
export const LazyStanceTrajectoryWorkbench = lazyNamed(
  loadStanceTrajectory,
  'StanceTrajectoryWorkbench',
)
export const LazyOutcomeWorkbench = lazyNamed(loadOutcome, 'OutcomeWorkbench')
export const LazyKnowledgeFlowWorkbench = lazyNamed(loadKnowledgeFlow, 'KnowledgeFlowWorkbench')
export const LazyNetworkSequenceWorkbench = lazyNamed(
  loadNetworkSequence,
  'NetworkSequenceWorkbench',
)
export const LazyStatisticalSynthesisWorkbench = lazyNamed(
  loadStatisticalSynthesis,
  'StatisticalSynthesisWorkbench',
)
export const LazyExperimentalDynamicsWorkbench = lazyNamed(
  loadExperimentalDynamics,
  'ExperimentalDynamicsWorkbench',
)
export const LazyInteractionDynamicsWorkbench = lazyNamed(
  loadInteractionDynamics,
  'InteractionDynamicsWorkbench',
)
export const LazyHowWeSpeak = lazyNamed(loadHowWeSpeak, 'HowWeSpeak')
export const LazyParticipantProfileSections = lazyNamed(
  loadParticipantProfileSections,
  'ParticipantProfileSections',
)
export const LazyChallengePacketPanel = lazyNamed(loadChallengePacketPanel, 'ChallengePacketPanel')
export const LazyExperimentalLabWorkbench = lazyNamed(
  loadExperimentalLabWorkbench,
  'ExperimentalLabWorkbench',
)
export const LazyCommunityFrontierPanels = lazyNamed(
  loadCommunityFrontierPanels,
  'CommunityFrontierPanels',
)

const NAV_CHUNK_LOADERS: Record<string, () => Promise<unknown>> = {
  Отношения: loadRelationshipAtlas,
  'Идеи и споры': loadIdeaHistory,
  Исследования: loadSavedStudies,
  'Методы и проверка': loadMethodsHub,
  'Как читать': loadGuide,
  Разметка: loadAnnotation,
  'Граф диалога': loadConversationGraph,
  Лингвистика: loadLinguistic,
  Аргументы: loadReasoningGraph,
  Идентичность: loadSemanticIdentity,
  Позиции: loadStanceTrajectory,
  Исходы: loadOutcome,
  'Потоки знаний': loadKnowledgeFlow,
  Динамика: loadInteractionDynamics,
  Состояния: loadSemanticState,
  Сети: loadNetworkSequence,
  Статистика: loadStatisticalSynthesis,
  Надёжность: loadRecoveryLab,
  Возможности: loadCapabilities,
  Эксперименты: loadExperimentalDynamics,
}

export function preloadNavChunk(navLabel: string): void {
  const loader = NAV_CHUNK_LOADERS[navLabel]
  if (loader) {
    void loader().catch(() => {
      // Best-effort hover prefetch; real navigation triggers LazyViewBoundary if chunk is missing.
    })
  }
}
