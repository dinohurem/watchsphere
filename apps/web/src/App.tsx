import { useEffect, useState, lazy, Suspense } from 'react'
import { Routes, Route, Navigate } from 'react-router-dom'
import { AppShell } from './components/ws/AppShell'
import { CurrencyProvider } from './contexts/CurrencyContext'
import { AdminLayout } from './components/layout/AdminLayout'
import { ProtectedRoute } from './features/auth/components/ProtectedRoute'
import { AdminRoute } from './features/auth/components/AdminRoute'
import { PageLoader } from './components/ui/PageLoader'
import { useAuthStore } from '@watchsphere/shared/stores'
import { api } from './services/api'
import { whenIdle } from './lib/market/queries'
import { V2Provider } from './contexts/V2Context'

// --- Lazy-loaded page components ---

// Auth pages
const RegisterPage = lazy(() => import('./features/auth/pages/RegisterPage').then(m => ({ default: m.RegisterPage })))
const OnboardingPage = lazy(() => import('./features/auth/pages/OnboardingPage').then(m => ({ default: m.OnboardingPage })))
const AuthHandoffPage = lazy(() => import('./features/auth/pages/AuthHandoffPage').then(m => ({ default: m.AuthHandoffPage })))
const ForgotPasswordPage = lazy(() => import('./features/auth/pages/ForgotPasswordPage').then(m => ({ default: m.ForgotPasswordPage })))
const VerifyResetCodePage = lazy(() => import('./features/auth/pages/VerifyResetCodePage').then(m => ({ default: m.VerifyResetCodePage })))
const ResetPasswordPage = lazy(() => import('./features/auth/pages/ResetPasswordPage').then(m => ({ default: m.ResetPasswordPage })))

// Signed-in app (redesign: same sections as the mobile app)
const WelcomePage = lazy(() => import('./features/landing/pages/WelcomePage').then(m => ({ default: m.WelcomePage })))
const loadHome = () => import('./features/app/home/HomePage')
const loadMarket = () => import('./features/app/market/MarketPage')
const loadWatch = () => import('./features/app/market/WatchPage')
const HomePage = lazy(() => loadHome().then(m => ({ default: m.HomePage })))
const MarketPage = lazy(() => loadMarket().then(m => ({ default: m.MarketPage })))
const WatchPage = lazy(() => loadWatch().then(m => ({ default: m.WatchPage })))
const loadRetail = () => import('./features/app/market/RetailPricesPage')
const loadActivity = () => import('./features/app/activity/ActivityPage')
const loadAlerts = () => import('./features/app/activity/AlertsPage')
const loadChecks = () => import('./features/app/checks/ChecksPage')
const loadAccount = () => import('./features/app/account/AccountPage')
const RetailPricesPage = lazy(() => loadRetail().then(m => ({ default: m.RetailPricesPage })))
const ActivityPage = lazy(() => loadActivity().then(m => ({ default: m.ActivityPage })))
const AlertsPage = lazy(() => loadAlerts().then(m => ({ default: m.AlertsPage })))
const ChecksPage = lazy(() => loadChecks().then(m => ({ default: m.ChecksPage })))
const AccountPage = lazy(() => loadAccount().then(m => ({ default: m.AccountPage })))
const PaymentCallbackPage = lazy(() => import('./features/payment/pages/PaymentCallbackPage').then(m => ({ default: m.PaymentCallbackPage })))

// Admin pages (each lazy-loaded individually instead of barrel import)
const AdminDashboard = lazy(() => import('./features/admin/pages/AdminDashboard').then(m => ({ default: m.AdminDashboard })))
const AdminUsers = lazy(() => import('./features/admin/pages/AdminUsers').then(m => ({ default: m.AdminUsers })))
const AdminPendingUsers = lazy(() => import('./features/admin/pages/AdminPendingUsers').then(m => ({ default: m.AdminPendingUsers })))
const AdminWatches = lazy(() => import('./features/admin/pages/AdminWatches').then(m => ({ default: m.AdminWatches })))
const AdminSerialReports = lazy(() => import('./features/admin/pages/AdminSerialReports').then(m => ({ default: m.AdminSerialReports })))
const AdminDealerNumbers = lazy(() => import('./features/admin/pages/AdminDealerNumbers').then(m => ({ default: m.AdminDealerNumbers })))
const AdminBracelets = lazy(() => import('./features/admin/pages/AdminBracelets').then(m => ({ default: m.AdminBracelets })))
const AdminNews = lazy(() => import('./features/admin/pages/AdminNews').then(m => ({ default: m.AdminNews })))
const AdminWatchlist = lazy(() => import('./features/admin/pages/AdminWatchlist').then(m => ({ default: m.AdminWatchlist })))
const AdminChatGroups = lazy(() => import('./features/admin/pages/AdminChatGroups').then(m => ({ default: m.AdminChatGroups })))
const AdminAIInsights = lazy(() => import('./features/admin/pages/AdminAIInsights').then(m => ({ default: m.AdminAIInsights })))
const AdminWhatsAppImport = lazy(() => import('./features/admin/pages/AdminWhatsAppImport').then(m => ({ default: m.AdminWhatsAppImport })))
const AdminWtbWtsGenerator = lazy(() => import('./features/admin/pages/AdminWtbWtsGenerator').then(m => ({ default: m.AdminWtbWtsGenerator })))
const AdminWhatsAppBridge = lazy(() => import('./features/admin/pages/AdminWhatsAppBridge').then(m => ({ default: m.AdminWhatsAppBridge })))
const AdminApproval = lazy(() => import('./features/admin/pages/AdminApproval').then(m => ({ default: m.AdminApproval })))
const AdminBulkFix = lazy(() => import('./features/admin/pages/AdminBulkFix').then(m => ({ default: m.AdminBulkFix })))
const AdminPriceCheck = lazy(() => import('./features/admin/pages/AdminPriceCheck').then(m => ({ default: m.AdminPriceCheck })))
const AdminRemarks = lazy(() => import('./features/admin/pages/AdminRemarks').then(m => ({ default: m.AdminRemarks })))
const AdminMatchingRules = lazy(() => import('./features/admin/pages/AdminMatchingRules').then(m => ({ default: m.AdminMatchingRules })))
const AdminActivity = lazy(() => import('./features/admin/pages/AdminActivity').then(m => ({ default: m.AdminActivity })))
const AdminBilling = lazy(() => import('./features/admin/pages/AdminBilling').then(m => ({ default: m.AdminBilling })))
const AdminSettings = lazy(() => import('./features/admin/pages/AdminSettings').then(m => ({ default: m.AdminSettings })))
const AdminListingFields = lazy(() => import('./features/admin/pages/AdminListingFields').then(m => ({ default: m.AdminListingFields })))
const AdminFilters = lazy(() => import('./features/admin/pages/AdminFilters').then(m => ({ default: m.AdminFilters })))
const AdminSupport = lazy(() => import('./features/admin/pages/AdminSupport').then(m => ({ default: m.AdminSupport })))

// Legal pages
const PrivacyPolicyPage = lazy(() => import('./features/legal/pages/PrivacyPolicyPage').then(m => ({ default: m.PrivacyPolicyPage })))
const TermsConditionsPage = lazy(() => import('./features/legal/pages/TermsConditionsPage').then(m => ({ default: m.TermsConditionsPage })))
const ContactPage = lazy(() => import('./features/legal/pages/ContactPage').then(m => ({ default: m.ContactPage })))

function App() {
  const isAuthenticated = useAuthStore((state) => state.isAuthenticated)
  const hasHydrated = useAuthStore((state) => state._hasHydrated)
  const login = useAuthStore((state) => state.login)
  const [isRestoringSession, setIsRestoringSession] = useState(true)

  // Try to restore session from stored tokens on app startup
  useEffect(() => {
    const restoreSession = async () => {
      if (!hasHydrated) return

      // If already authenticated from zustand persist, we're done
      if (isAuthenticated) {
        setIsRestoringSession(false)
        return
      }

      try {
        // Check if we have a stored token
        const token = localStorage.getItem('auth_token')
        const refreshToken = localStorage.getItem('refresh_token')

        if (token) {
          // Try to get current user with the stored token
          try {
            const response = await api.get('/auth/me')
            if (response.data) {
              // Restore the session
              login(response.data, token)
              setIsRestoringSession(false)
              return
            }
          } catch (error: any) {
            // Token might be expired, try refresh if we have refresh token
            if (refreshToken && error.response?.status === 401) {
              try {
                const refreshResponse = await api.post('/auth/refresh', {
                  refresh_token: refreshToken,
                })
                const { user, access_token, refresh_token: newRefreshToken } = refreshResponse.data

                localStorage.setItem('auth_token', access_token)
                localStorage.setItem('refresh_token', newRefreshToken)

                login(user, access_token)
                setIsRestoringSession(false)
                return
              } catch (refreshError) {
                // Refresh failed, clear tokens
                localStorage.removeItem('auth_token')
                localStorage.removeItem('refresh_token')
              }
            }
          }
        }
      } catch (error) {
        console.error('Error restoring session:', error)
      }

      setIsRestoringSession(false)
    }

    restoreSession()
  }, [hasHydrated, isAuthenticated, login])

  // The main app screens' code is downloaded in idle time, so switching to them never waits
  // for a chunk.
  useEffect(() => {
    if (!isAuthenticated) return
    return whenIdle(() => {
      // Every section of the app shell, so no tab ever waits for its code.
      for (const load of [loadHome, loadMarket, loadWatch, loadActivity, loadChecks, loadAccount,
        loadAlerts, loadRetail]) {
        void load()
      }
    }, 3000)
  }, [isAuthenticated])

  // Show loading while hydrating or restoring session
  if (!hasHydrated || isRestoringSession) {
    return null
  }
  return (
    <V2Provider>
    <Suspense fallback={<PageLoader />}>
      <Routes>
        {/* Public routes */}
        <Route path="/" element={<WelcomePage />} />
        <Route path="/login" element={<WelcomePage />} />
        <Route path="/register" element={<RegisterPage />} />
        <Route path="/onboarding" element={<OnboardingPage />} />
        <Route path="/forgot-password" element={<ForgotPasswordPage />} />
        <Route path="/verify-reset-code" element={<VerifyResetCodePage />} />
        <Route path="/reset-password" element={<ResetPasswordPage />} />
        <Route path="/privacy-policy" element={<PrivacyPolicyPage />} />
        <Route path="/privacy" element={<Navigate to="/privacy-policy" replace />} />
        <Route path="/terms-conditions" element={<TermsConditionsPage />} />
        <Route path="/terms" element={<Navigate to="/terms-conditions" replace />} />
        <Route path="/contact" element={<ContactPage />} />
        <Route path="/payment-callback" element={<PaymentCallbackPage />} />
        <Route path="/auth/handoff" element={<AuthHandoffPage />} />

        {/* Admin routes */}
        <Route
          path="/admin"
          element={
            <AdminRoute>
              <AdminLayout />
            </AdminRoute>
          }
        >
          <Route index element={<AdminDashboard />} />
          <Route path="users" element={<AdminUsers />} />
          <Route path="users/pending" element={<AdminPendingUsers />} />
          <Route path="watches" element={<AdminWatches />} />
          <Route path="serial-reports" element={<AdminSerialReports />} />
          <Route path="dealer-numbers" element={<AdminDealerNumbers />} />
          <Route path="bracelets" element={<AdminBracelets />} />
          <Route path="news" element={<AdminNews />} />
          <Route path="watchlist" element={<AdminWatchlist />} />
          <Route path="chat-groups" element={<AdminChatGroups />} />
          <Route path="ai-insights" element={<AdminAIInsights />} />
          <Route path="whatsapp" element={<AdminWhatsAppImport />} />
          <Route path="whatsapp-bridge" element={<AdminWhatsAppBridge />} />
          <Route path="wtb-wts" element={<AdminWtbWtsGenerator />} />
          <Route path="remarks" element={<AdminRemarks />} />
          <Route path="matching-rules" element={<AdminMatchingRules />} />
          <Route path="approval" element={<AdminApproval />} />
          <Route path="price-check" element={<AdminPriceCheck />} />
          <Route path="bulk-fix" element={<AdminBulkFix />} />
          <Route path="activity" element={<AdminActivity />} />
          <Route path="billing" element={<AdminBilling />} />
          <Route path="settings" element={<AdminSettings />} />
          <Route path="listing-fields" element={<AdminListingFields />} />
          <Route path="filters" element={<AdminFilters />} />
          <Route path="support" element={<AdminSupport />} />
        </Route>

        {/* Signed-in app */}
        <Route
          path="/app"
          element={
            <ProtectedRoute>
              <CurrencyProvider>
                <AppShell />
              </CurrencyProvider>
            </ProtectedRoute>
          }
        >
          <Route index element={<HomePage />} />
          <Route path="market" element={<MarketPage />} />
          <Route path="market/:id" element={<WatchPage />} />
          <Route path="market/:id/retail" element={<RetailPricesPage />} />
          <Route path="activity" element={<ActivityPage />} />
          <Route path="alerts" element={<AlertsPage />} />
          <Route path="checks" element={<ChecksPage />} />
          <Route path="checks/:tool" element={<ChecksPage />} />
          <Route path="account/*" element={<AccountPage />} />
          {/* Released iPhone builds open /app/profile/billing to subscribe */}
          <Route path="profile/billing" element={<Navigate to="/app/account/billing" replace />} />
          <Route path="profile/*" element={<Navigate to="/app/account" replace />} />
          {/* Old web-only sections and bookmarks land on Home */}
          <Route path="*" element={<Navigate to="/app" replace />} />
        </Route>
      </Routes>
    </Suspense>
    </V2Provider>
  )
}

export default App
