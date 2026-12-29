import { type CSSProperties, type ReactNode, useEffect, useState } from 'react'

import { HetairaLogo } from './HetairaLogo'

/**
 * Placeholders that hold the place of a block until its data arrives.
 * They are flat and even on purpose: outlines, hatching and bars mean something in our charts,
 * so a placeholder must not look like data.
 */
export function Skel({ w = '100%', h = 14, r }: { w?: number | string; h?: number; r?: number }) {
  const style: CSSProperties = { width: w, height: h, borderRadius: r }
  return <span className="sk" style={style} />
}

/** Announces the wait once; the shapes themselves are hidden from screen readers. */
export function SkeletonBox({
  label,
  className = '',
  children,
}: {
  /** Leave out when a neighbour already announces the same wait. */
  label?: string
  className?: string
  children: ReactNode
}) {
  return (
    <div className={`sk-box ${className}`.trim()}>
      {label ? (
        <p className="sr-only" role="status">
          {label}
        </p>
      ) : null}
      <div className="sk-shapes" aria-hidden="true">
        {children}
      </div>
    </div>
  )
}

const LINE_WIDTHS = ['92%', '78%', '86%', '64%']

export function SkeletonLines({ rows = 3 }: { rows?: number }) {
  return (
    <span className="sk-lines">
      {Array.from({ length: rows }, (_, i) => (
        <Skel key={i} w={LINE_WIDTHS[i % LINE_WIDTHS.length]} />
      ))}
    </span>
  )
}

/** Rows of the left-hand lists: people, pairs, threads, studies. */
export function SkeletonPicks({
  label,
  rows = 7,
  avatar = false,
  search = false,
}: {
  label?: string
  rows?: number
  avatar?: boolean
  /** The list comes with a search box above it. */
  search?: boolean
}) {
  return (
    <>
      {search ? (
        <SkeletonBox>
          <span className="sk sk-find" />
        </SkeletonBox>
      ) : null}
      <SkeletonBox label={label} className="sk-picks">
        {Array.from({ length: rows }, (_, i) => (
          <span className="sk-pick" key={i}>
            {avatar ? <Skel w={32} h={32} r={16} /> : null}
            <Skel w={['68%', '54%', '74%', '60%'][i % 4]} />
          </span>
        ))}
      </SkeletonBox>
    </>
  )
}

/** One card with a heading and the area of its chart. */
export function SkeletonFigure({ height = 220 }: { height?: number }) {
  return (
    <span className="sk-fig">
      <Skel w="62%" h={24} />
      <Skel w="44%" />
      <Skel h={height} r={8} />
    </span>
  )
}

/** The reading column of a page: a title, a lead and the first figure. */
export function SkeletonDetail({ label, title = true }: { label?: string; title?: boolean }) {
  return (
    <SkeletonBox label={label} className="sk-detail">
      {title ? (
        <span className="sk-head">
          <Skel w="min(320px, 70%)" h={30} />
          <Skel w="min(560px, 92%)" h={16} />
        </span>
      ) : null}
      <SkeletonFigure height={260} />
      <SkeletonLines rows={4} />
    </SkeletonBox>
  )
}

/** Shown while the code of a section is on its way; same outline as the section itself. */
export function SkeletonPage({ label, list = false }: { label: string; list?: boolean }) {
  return (
    <main className={list ? 'vw-page' : 'vw-page mt-page'}>
      {list ? (
        <div className="vw-list">
          <Skel w="48%" h={18} />
          <SkeletonPicks label="Загружаем список…" />
        </div>
      ) : null}
      <div className="vw-main">
        <SkeletonDetail label={label} />
      </div>
    </main>
  )
}

/** The controls that need the archive's day-by-day data keep their place until it is loaded. */
export function SkeletonSplitControls() {
  return (
    <span className="sk-split" aria-hidden="true">
      <Skel h={8} r={4} />
      <Skel h={40} r={6} />
    </span>
  )
}

const SLOW_AFTER_MS = 4_000

/** «Портрет сообщества» before its numbers: the title is already true, the rest is reserved. */
export function PortraitSkeleton() {
  const [slow, setSlow] = useState(false)
  useEffect(() => {
    const timer = window.setTimeout(() => setSlow(true), SLOW_AFTER_MS)
    return () => window.clearTimeout(timer)
  }, [])
  return (
    <section className="portrait-panel" aria-label="Живой портрет группы">
      <header className="ov-head">
        <div>
          <h1>Портрет сообщества</h1>
          <Skel w="min(480px, 90%)" h={20} />
        </div>
        <div className="ov-split" aria-hidden="true">
          <Skel w={132} h={18} />
          <Skel h={40} r={6} />
          <SkeletonSplitControls />
        </div>
      </header>
      <div className="hx-fig hx-hero sk-hero">
        <SkeletonBox label="Загружаем портрет группы…">
          <Skel w="72%" h={30} />
          <Skel w="54%" />
          <Skel h={176} r={8} />
          <span className="sk-two">
            <Skel h={52} r={6} />
            <Skel h={52} r={6} />
          </span>
          <SkeletonLines rows={4} />
        </SkeletonBox>
        <p className="ov-note sk-slow" role="status">
          {slow ? 'Считаем по всему архиву. Дольше всего это в первый раз.' : null}
        </p>
      </div>
    </section>
  )
}

/** The whole window before the first answer of the server. */
export function AppSkeleton({ page }: { page: 'portrait' | 'list' | 'page' }) {
  return (
    <div className="app-shell sk-app">
      <aside className="sidebar" aria-hidden="true">
        <span className="sk-brand">
          <HetairaLogo size={24} />
          <b>Hetaira</b>
        </span>
        <span className="sk-nav">
          {[58, 86, 94, 104, 66, 112].map((w) => (
            <span key={w}>
              <Skel w={20} h={20} r={5} />
              <Skel w={w} />
            </span>
          ))}
        </span>
      </aside>
      <div className="app-main">
        <div className="topbar" aria-hidden="true">
          <Skel w="min(346px, 45%)" h={42} r={7} />
          <Skel w="min(420px, 50%)" h={40} r={7} />
        </div>
        <p className="sr-only" role="status">
          Открываем обсерваторию…
        </p>
        {page === 'portrait' ? (
          <main className="overview-with-findings">
            <PortraitSkeleton />
          </main>
        ) : (
          <SkeletonPage label="Загружаем раздел…" list={page === 'list'} />
        )}
      </div>
    </div>
  )
}
