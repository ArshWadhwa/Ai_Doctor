import React from 'react';
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import { AuthProvider, useAuth } from './contexts/AuthContext';
import LandingPage from './components/LandingPage';
import ConsultationPage from './components/ConsultationPage';
import AuthPage from './components/AuthPage';
import Dashboard from './components/Dashboard';
import ConsultationHistory from './components/ConsultationHistory';
import HealthInsights from './components/HealthInsights';
import Profile from './components/Profile';
import PharmacyBills from './components/PharmacyBills';
import Workspace, { ThemeProvider } from './components/Workspace';
import './App.css';

function SessionRoute({ publicOnly = false }) {
  const { user, loading } = useAuth();
  if (loading) return <div className="session-loading" role="status">Loading Medly…</div>;
  if (publicOnly) return user ? <Navigate to="/dashboard" replace /> : <AuthPage />;
  return user ? <Workspace key={user.id} /> : <Navigate to="/auth" replace />;
}

function App() {
  return (
    <AuthProvider>
      <BrowserRouter>
        <ThemeProvider>
          <Routes>
            <Route path="/" element={<LandingPage />} />
            <Route path="/auth" element={<SessionRoute publicOnly />} />
            <Route element={<SessionRoute />}>
              <Route path="/dashboard" element={<Dashboard />} />
              <Route path="/health-insights" element={<HealthInsights />} />
              <Route path="/bills" element={<PharmacyBills />} />
              <Route path="/profile" element={<Profile />} />
              <Route path="/consultation" element={<ConsultationPage />} />
              <Route path="/consultation-history" element={<ConsultationHistory />} />
            </Route>
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </ThemeProvider>
      </BrowserRouter>
    </AuthProvider>
  );
}
export default App;
