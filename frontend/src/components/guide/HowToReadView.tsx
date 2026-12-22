import { ChainExplainer } from './ChainExplainer'
import { KitagawaExplainer } from './KitagawaExplainer'
import { SignsExplainer } from './SignsExplainer'
import {
  AuthorsExplainer,
  ProtocolsExplainer,
  SnapshotsExplainer,
} from './SnapshotsAuthorsProtocolsExplainer'

export type GuideChapterId =
  | 'signs'
  | 'chain'
  | 'kitagawa'
  | 'snapshots'
  | 'authors'
  | 'protocols'

const CHAPTERS: Array<{ id: GuideChapterId; label: string; title: string; lead: string }> = [
  {
    id: 'signs',
    label: 'Знаки',
    title: 'Как читать Hetaira',
    lead: 'Один и тот же знак значит одно и то же на всех экранах. Выучить нужно четыре.',
  },
  {
    id: 'chain',
    label: 'От вывода к тексту',
    title: 'От вывода к тексту (L3 → L0)',
    lead: 'Каждый вывод стоит на трёх слоях. По ним можно спуститься до точного места в реплике.',
  },
  {
    id: 'kitagawa',
    label: 'Сдвиг и состав',
    title: 'Сдвиг, состав и неизвестное',
    lead: 'Среднее может расти, даже если никто не изменился. Проверьте это на живых ползунках.',
  },
  {
    id: 'snapshots',
    label: 'Снимки',
    title: 'Снимки не переписываются',
    lead: 'Архив растёт и пополняется, а сохранённое исследование остаётся верным своему снимку.',
  },
  {
    id: 'authors',
    label: 'Авторы',
    title: 'Кто говорит и насколько мы уверены',
    lead: 'Неизвестные авторы и обратимые связи аккаунтов остаются прозрачными на каждом шаге.',
  },
  {
    id: 'protocols',
    label: 'Протоколы',
    title: 'Как проверка защищена от самообмана',
    lead: 'Четыре протокола записываются до того, как кто-то увидит итоговые метрики.',
  },
]

type HowToReadViewProps = {
  chapter: GuideChapterId
  onSelectChapter: (chapter: GuideChapterId) => void
  onNavigate: (nav: string) => void
}

export function HowToReadView({
  chapter,
  onSelectChapter,
  onNavigate,
}: HowToReadViewProps) {
  const activeMeta = CHAPTERS.find((c) => c.id === chapter) ?? CHAPTERS[0]

  return (
    <div className="hx-page">
      <header className="hx-ph">
        <h1>{activeMeta.title}</h1>
        <p className="hx-lead">{activeMeta.lead}</p>
      </header>

      <div className="hx-seg" role="tablist" aria-label="Главы руководства">
        {CHAPTERS.map((item) => (
          <button
            key={item.id}
            type="button"
            role="tab"
            aria-selected={item.id === activeMeta.id}
            aria-pressed={item.id === activeMeta.id}
            className={item.id === activeMeta.id ? 'active' : undefined}
            onClick={() => onSelectChapter(item.id)}
          >
            {item.label}
          </button>
        ))}
      </div>

      {activeMeta.id === 'signs' ? <SignsExplainer onNavigate={onNavigate} /> : null}
      {activeMeta.id === 'chain' ? <ChainExplainer /> : null}
      {activeMeta.id === 'kitagawa' ? (
        <KitagawaExplainer onOpenOverview={() => onNavigate('Обзор')} />
      ) : null}
      {activeMeta.id === 'snapshots' ? <SnapshotsExplainer /> : null}
      {activeMeta.id === 'authors' ? <AuthorsExplainer /> : null}
      {activeMeta.id === 'protocols' ? (
        <ProtocolsExplainer onOpenAnnotations={() => onNavigate('Разметка')} />
      ) : null}
    </div>
  )
}
