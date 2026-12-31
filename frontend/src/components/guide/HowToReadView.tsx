import '../../styles/guide.css'
import '../../styles/studies.css'
import { DialogTabs } from '../dialogs/Dialog'
import { AuthorsExplainer } from './AuthorsExplainer'
import { ChainExplainer } from './ChainExplainer'
import { KitagawaExplainer } from './KitagawaExplainer'
import { ProtocolsExplainer } from './ProtocolsExplainer'
import { SignsExplainer } from './SignsExplainer'
import { SnapshotsExplainer } from './SnapshotsExplainer'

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
    title: 'От вывода к тексту',
    lead: 'Каждый вывод стоит на трёх слоях. По ним можно спуститься до конкретного места в реплике.',
  },
  {
    id: 'kitagawa',
    label: 'Сдвиг и состав',
    title: 'Сдвиг, состав и неизвестное',
    lead: 'Среднее может расти, даже если никто не изменился. Сначала пример, потом два опыта с ползунками.',
  },
  {
    id: 'snapshots',
    label: 'Снимки',
    title: 'Снимки не переписываются',
    lead: 'Архив растёт и правится, а сохранённое исследование должно читаться так же, как в день записи.',
  },
  {
    id: 'authors',
    label: 'Авторы',
    title: 'Кто говорит и насколько мы уверены',
    lead: 'Автора можно не знать, а два аккаунта могут принадлежать одному человеку. Обе неопределённости видны и обратимы.',
  },
  {
    id: 'protocols',
    label: 'Протоколы',
    title: 'Как проверка защищена от самообмана',
    lead: 'Четыре протокола записываются до того, как кто-то увидит результат.',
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
    <div className="vw-page mt-page gd-page">
      <div className="vw-main">
        <header className="vw-head">
          <div>
            <h1>{activeMeta.title}</h1>
            <p className="vw-lead">{activeMeta.lead}</p>
          </div>
        </header>
        <div className="gd-tabs">
          <DialogTabs
            label="Главы руководства"
            value={activeMeta.id}
            tabs={CHAPTERS}
            onChange={onSelectChapter}
          />
          <p>Архив и числа в примерах придуманы, с вашим корпусом они не связаны.</p>
        </div>

        {activeMeta.id === 'signs' ? <SignsExplainer onNavigate={onNavigate} /> : null}
        {activeMeta.id === 'chain' ? <ChainExplainer /> : null}
        {activeMeta.id === 'kitagawa' ? (
          <KitagawaExplainer onOpenOverview={() => onNavigate('Обзор')} />
        ) : null}
        {activeMeta.id === 'snapshots' ? <SnapshotsExplainer /> : null}
        {activeMeta.id === 'authors' ? <AuthorsExplainer onNavigate={onNavigate} /> : null}
        {activeMeta.id === 'protocols' ? (
          <ProtocolsExplainer onOpenAnnotations={() => onNavigate('Разметка')} />
        ) : null}
      </div>
    </div>
  )
}
