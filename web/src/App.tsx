import { BrowserRouter, Navigate, Outlet, Route, Routes, useLocation } from 'react-router-dom'
import AppShell from './components/AppShell'
import { Spinner } from './components/ui'
import { AuthProvider, useAuth } from './context/AuthContext'
import { ReviewModalProvider } from './context/ReviewModalContext'
import { ToastProvider } from './context/ToastContext'
import ContractDetailPage from './pages/ContractDetailPage'
import ContractsPage from './pages/ContractsPage'
import DashboardPage from './pages/DashboardPage'
import HelpPage from './pages/HelpPage'
import LoginPage from './pages/LoginPage'
import ManualReviewPage from './pages/ManualReviewPage'
import ReportsPage from './pages/ReportsPage'
import RulesPage from './pages/RulesPage'
import SettingsPage from './pages/SettingsPage'
import TasksPage from './pages/TasksPage'
import TemplatesPage from './pages/TemplatesPage'

function BootScreen() {
  return (
    <div className="boot-screen">
      <span className="boot-brand">
        <span className="brand-mark"><Spinner size={20} /></span>
        <strong>衡契</strong>
      </span>
      <span>正在进入审查工作台…</span>
    </div>
  )
}

function ProtectedRoute() {
  const { user, initializing } = useAuth()
  const location = useLocation()
  if (initializing) return <BootScreen />
  if (!user) return <Navigate to="/login" replace state={{ from: location.pathname }} />
  return <Outlet />
}

export default function App() {
  return (
    <BrowserRouter>
      <ToastProvider>
        <AuthProvider>
          <ReviewModalProvider>
            <Routes>
              <Route path="/login" element={<LoginPage />} />
              <Route element={<ProtectedRoute />}>
                <Route element={<AppShell />}>
                  <Route path="/" element={<DashboardPage />} />
                  <Route path="/contracts" element={<ContractsPage />} />
                  <Route path="/tasks" element={<TasksPage />} />
                  <Route path="/tasks/:contractId" element={<ContractDetailPage />} />
                  <Route path="/manual-reviews" element={<ManualReviewPage />} />
                  <Route path="/templates" element={<TemplatesPage />} />
                  <Route path="/rules" element={<RulesPage />} />
                  <Route path="/reports" element={<ReportsPage />} />
                  <Route path="/settings" element={<SettingsPage />} />
                  <Route path="/help" element={<HelpPage />} />
                </Route>
              </Route>
              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
          </ReviewModalProvider>
        </AuthProvider>
      </ToastProvider>
    </BrowserRouter>
  )
}
