import { type ComponentType, lazy } from 'react'

function lazyNamed<TProps, TKey extends string>(
  loader: () => Promise<Record<TKey, ComponentType<TProps>>>,
  exportName: TKey,
) {
  return lazy(() => loader().then((mod) => ({ default: mod[exportName] })))
}

// Primary secondary-tab views (lazy-loaded on first navigation or hover-intent prefetch)
const loadRelationshipAtlas = () => import('./components/RelationshipAtlasView')
const loadIdeaHistory = () => import('./components/IdeaHistoryView')
const loadSavedStudies = () => import('./components/studies/SavedStudiesView')
const loadMethodsHub = () => import('./components/MethodsHubView')
const loadGuide = () => import('./components/guide/HowToReadView')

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

export const LazyRelationshipAtlasView = lazyNamed(loadRelationshipAtlas, 'RelationshipAtlasView')
export const LazyIdeaHistoryView = lazyNamed(loadIdeaHistory, 'IdeaHistoryView')
export const LazySavedInvestigationsView = lazyNamed(loadSavedStudies, 'SavedInvestigationsView')
export const LazyMethodsHubView = lazyNamed(loadMethodsHub, 'MethodsHubView')
export const LazyHowToReadView = lazyNamed(loadGuide, 'HowToReadView')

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
    void loader()
  }
}
