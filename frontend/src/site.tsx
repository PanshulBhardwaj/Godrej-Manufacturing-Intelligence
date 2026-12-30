import { lazy, Suspense } from 'react'
import { useLocation } from 'react-router-dom'
import { AppProvider } from './ctx'
import { SignedIn } from './components/session'

const Landing = lazy(() => import('./pages/Landing')), Login = lazy(() => import('./pages/Login')), App = lazy(() => import('./App'))
/** Two public pages, which ask the server for nothing that needs an account, and behind them the app. */
export default function Site() {
  const { pathname } = useLocation()
  return <Suspense fallback={null}>{pathname === '/' ? <Landing /> : pathname === '/login' ? <Login /> : <SignedIn><AppProvider><App /></AppProvider></SignedIn>}</Suspense>
}
