import { Component, type ErrorInfo, type ReactNode } from 'react'

interface ErrorBoundaryProps {
  children: ReactNode
}

interface ErrorBoundaryState {
  hasError: boolean
  errorMessage: string
}

export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = {
    hasError: false,
    errorMessage: '',
  }

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return {
      hasError: true,
      errorMessage: error?.message || 'Unexpected rendering error.',
    }
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error('[CyElec ErrorBoundary]', error, info.componentStack)
  }

  render() {
    if (!this.state.hasError) {
      return this.props.children
    }
    const isEl =
      typeof window !== 'undefined' &&
      (window.location.pathname.startsWith('/el') || window.location.search.includes('lang=el'))
    return (
      <div
        role="alert"
        style={{
          maxWidth: '520px',
          margin: '72px auto',
          padding: '24px',
          borderRadius: '10px',
          border: '1px solid #cbd5e1',
          background: '#ffffff',
          color: '#0f172a',
          fontFamily: 'system-ui, -apple-system, sans-serif',
          boxShadow: '0 8px 24px rgba(15, 23, 42, 0.08)',
        }}
      >
        <h2 style={{ margin: '0 0 8px', fontSize: '18px' }}>
          {isEl ? 'Προέκυψε σφάλμα απεικόνισης' : 'Workbench Display Error'}
        </h2>
        <p style={{ margin: '0 0 12px', fontSize: '13.5px', color: '#475569' }}>
          {isEl
            ? 'Η διεπαφή CyElec αντιμετώπισε μη αναμενόμενο σφάλμα. Τα δεδομένα του έργου σας δεν χάθηκαν.'
            : 'The CyElec workbench encountered an unexpected rendering error. You can recover or reload the page.'}
        </p>
        {this.state.errorMessage && (
          <pre
            style={{
              margin: '0 0 16px',
              padding: '10px',
              borderRadius: '6px',
              background: '#f8fafc',
              border: '1px solid #e2e8f0',
              fontSize: '12px',
              whiteSpace: 'pre-wrap',
              wordBreak: 'break-word',
              color: '#b91c1c',
            }}
          >
            {this.state.errorMessage}
          </pre>
        )}
        <div style={{ display: 'flex', gap: '8px' }}>
          <button
            type="button"
            onClick={() => this.setState({ hasError: false, errorMessage: '' })}
            style={{
              padding: '8px 14px',
              borderRadius: '6px',
              border: '1px solid #cbd5e1',
              background: '#f8fafc',
              cursor: 'pointer',
              fontWeight: 600,
            }}
          >
            {isEl ? 'Επαναφορά Προβολής' : 'Reset View'}
          </button>
          <button
            type="button"
            onClick={() => window.location.reload()}
            style={{
              padding: '8px 14px',
              borderRadius: '6px',
              border: 'none',
              background: '#13294b',
              color: '#ffffff',
              cursor: 'pointer',
              fontWeight: 600,
            }}
          >
            {isEl ? 'Επαναφόρτωση Σελίδας' : 'Reload Page'}
          </button>
        </div>
      </div>
    )
  }
}
