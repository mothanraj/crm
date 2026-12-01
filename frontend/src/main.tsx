import React from 'react';
import ReactDOM from 'react-dom/client';
import './index.css';
import { AppRoutes } from './routes/router';
import { ErrorBoundary } from './components/ErrorBoundary';

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <ErrorBoundary>
      <AppRoutes />
    </ErrorBoundary>
  </React.StrictMode>,
);
