import { Component, createContext, type ReactNode, Suspense } from 'react'

export const LazyRetryContext = createContext(0)

type LazyViewBoundaryProps = {
  resetKey: string
  children: ReactNode
}

type LazyViewBoundaryState = {
  error: Error | null
  retryNonce: number
}

const DEFAULT_FALLBACK = (
  <div className="overview-with-findings">
    <p className="ov-note" role="status">
      Загружаем раздел…
    </p>
  </div>
)

/**
 * ErrorBoundary + Suspense wrapper around lazy-loaded route chunks.
 * Automatically resets when navigating to another tab/corpus (`resetKey`) and offers a
 * Russian-language retry/reload fallback if a dynamic import fails (e.g. stale asset hash).
 */
export class LazyViewBoundary extends Component<LazyViewBoundaryProps, LazyViewBoundaryState> {
  state: LazyViewBoundaryState = {
    error: null,
    retryNonce: 0,
  }

  static getDerivedStateFromError(error: Error): Partial<LazyViewBoundaryState> {
    return { error }
  }

  componentDidUpdate(prevProps: LazyViewBoundaryProps) {
    if (prevProps.resetKey !== this.props.resetKey && this.state.error !== null) {
      this.setState((prev) => ({ error: null, retryNonce: prev.retryNonce + 1 }))
    }
  }

  handleRetry = () => {
    this.setState((prev) => ({ error: null, retryNonce: prev.retryNonce + 1 }))
  }

  render() {
    if (this.state.error) {
      return (
        <main className="overview-with-findings" aria-label="Ошибка загрузки раздела">
          <div className="search-banner error" role="alert">
            <p>
              <strong>Не удалось загрузить модуль раздела.</strong> Возможно, приложение было
              обновлено или возникла временная ошибка сети.
            </p>
            <div className="vw-acts">
              <button type="button" className="vw-btn primary" onClick={this.handleRetry}>
                Повторить загрузку
              </button>
              <button
                type="button"
                className="vw-btn"
                onClick={() => window.location.reload()}
              >
                Обновить страницу
              </button>
            </div>
          </div>
        </main>
      )
    }

    return (
      <LazyRetryContext.Provider value={this.state.retryNonce}>
        <Suspense
          key={`${this.props.resetKey}:${this.state.retryNonce}`}
          fallback={DEFAULT_FALLBACK}
        >
          {this.props.children}
        </Suspense>
      </LazyRetryContext.Provider>
    )
  }
}
