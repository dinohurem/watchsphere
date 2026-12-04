import { useState, useEffect } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { signOut } from '@/features/app/account/signOut'
import { Bell, Search, LogOut } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { useAuthStore } from '@watchsphere/shared/stores'
import { API_CONFIG } from '@/config/api'

export function Header() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const user = useAuthStore((state) => state.user)
  const [notificationCount, setNotificationCount] = useState(0)

  // Fetch unread notification count
  useEffect(() => {
    const fetchUnreadCount = async () => {
      try {
        const token = localStorage.getItem('auth_token')
        if (!token) return

        const response = await fetch(`${API_CONFIG.baseURL}/notifications?limit=1`, {
          headers: {
            'Authorization': `Bearer ${token}`
          }
        })
        if (response.ok) {
          const data = await response.json()
          setNotificationCount(data.unread_count || 0)
        }
      } catch (error) {
        console.error('Failed to fetch notification count:', error)
      }
    }
    fetchUnreadCount()
  }, [])

  const currentHour = new Date().getHours()
  const greeting =
    currentHour < 12 ? t('header.goodMorning') :
    currentHour < 18 ? t('header.goodAfternoon') : t('header.goodEvening')

  const queryClient = useQueryClient()

  // signOut also removes the stored tokens; without that the session was restored on the next
  // load and an admin landed on /admin again
  const handleLogout = () => signOut(navigate, () => queryClient.clear())

  return (
    <header className="bg-white border-b h-16 flex items-center justify-between px-6">
      <div>
        <h2 className="text-lg font-semibold text-gray-900">
          {greeting}, {user?.name || 'User'}
        </h2>
      </div>

      <div className="flex items-center gap-4">
        {/* Search */}
        <button className="p-2 hover:bg-gray-100 rounded-lg transition-colors">
          <Search className="w-5 h-5 text-gray-600" />
        </button>

        {/* Notifications */}
        <button className="p-2 hover:bg-gray-100 rounded-lg transition-colors relative">
          <Bell className="w-5 h-5 text-gray-600" />
          {notificationCount > 0 && (
            <span className="absolute top-1 right-1 w-2 h-2 bg-red-500 rounded-full"></span>
          )}
        </button>

        {/* User avatar */}
        {user?.profile_image_url ? (
          <img
            src={user.profile_image_url}
            alt={user.name || 'User'}
            className="w-8 h-8 rounded-full object-cover"
          />
        ) : (
          <div className="w-8 h-8 bg-primary rounded-full flex items-center justify-center">
            <span className="text-white text-sm font-medium">
              {user?.name?.charAt(0).toUpperCase() || 'U'}
            </span>
          </div>
        )}

        {/* Logout */}
        <button
          onClick={handleLogout}
          className="p-2 hover:bg-gray-100 rounded-lg transition-colors"
          title={t('header.logout')}
        >
          <LogOut className="w-5 h-5 text-gray-600" />
        </button>
      </div>
    </header>
  )
}
