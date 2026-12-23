import React from 'react';

type State = { error: Error | null };

/** Prevents a single render error from blanking the whole application. */
export class ErrorBoundary extends React.Component<React.PropsWithChildren, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo) {
    if (import.meta.env.DEV) {
      // Dev only: surface the real error + component stack for debugging.
      console.error('UI render error', error, info?.componentStack);
    } else {
      // Don't log error objects in production: messages can contain lead/customer data.
      console.error('UI render error');
    }
  }

  render() {
    if (this.state.error) {
      return (
        <div style={{ padding: 24, fontFamily: 'inherit', color: '#3F443B' }}>
          <h2>Something went wrong</h2>
          <p>Please refresh the page. If the problem continues, contact your administrator.</p>
          <button type="button" onClick={() => location.reload()}>Reload</button>
        </div>
      );
    }
    return this.props.children;
  }
}
