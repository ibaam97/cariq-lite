import type { ReactNode } from 'react'
import { Navigate, Route, Routes } from 'react-router-dom'
import { getAccessToken } from './api/client'
import { AuthPage } from './pages/AuthPage'
import { CarDetailPage } from './pages/CarDetailPage'
import { CarsPage } from './pages/CarsPage'
import { ConversationPage } from './pages/ConversationPage'
import { AccountPage } from './pages/AccountPage'

function Protected({ children }: { children: ReactNode }) {
  return getAccessToken() ? children : <Navigate to="/login" replace />
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<AuthPage mode="login" />} />
      <Route path="/register" element={<AuthPage mode="register" />} />
      <Route
        path="/cars"
        element={
          <Protected>
            <CarsPage />
          </Protected>
        }
      />
      <Route
        path="/account"
        element={
          <Protected>
            <AccountPage />
          </Protected>
        }
      />
      <Route
        path="/cars/:carId"
        element={
          <Protected>
            <CarDetailPage />
          </Protected>
        }
      />
      <Route
        path="/conversations/:conversationId"
        element={
          <Protected>
            <ConversationPage />
          </Protected>
        }
      />
      <Route path="*" element={<Navigate to={getAccessToken() ? '/cars' : '/login'} replace />} />
    </Routes>
  )
}
