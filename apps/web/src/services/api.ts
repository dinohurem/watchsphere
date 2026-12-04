import axios, { AxiosError, InternalAxiosRequestConfig } from 'axios'
import { API_CONFIG } from '@/config/api'
import { clearPersisted } from '@/lib/queryPersist'

// Flag to prevent multiple refresh attempts
let isRefreshing = false
let failedQueue: Array<{
  resolve: (value?: unknown) => void
  reject: (reason?: unknown) => void
}> = []

const processQueue = (error: Error | null, token: string | null = null) => {
  failedQueue.forEach((prom) => {
    if (error) {
      prom.reject(error)
    } else {
      prom.resolve(token)
    }
  })
  failedQueue = []
}

export const api = axios.create({
  baseURL: API_CONFIG.baseURL,
  timeout: API_CONFIG.timeout,
  headers: {
    'Content-Type': 'application/json',
  },
})

/** Seconds until the access token expires (null when it carries no readable exp). */
function secondsLeft(token: string): number | null {
  try {
    const payload = JSON.parse(atob(token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/')))
    return typeof payload.exp === 'number' ? payload.exp - Date.now() / 1000 : null
  } catch {
    return null
  }
}

// One refresh at a time, shared by every request that finds the token expired.
let proactiveRefresh: Promise<string | null> | null = null
function refreshBeforeRequest(): Promise<string | null> {
  if (!proactiveRefresh) {
    proactiveRefresh = (async () => {
      const refreshToken = localStorage.getItem('refresh_token')
      if (!refreshToken) return null
      try {
        const { data } = await axios.post(`${API_CONFIG.baseURL}/auth/refresh`, {
          refresh_token: refreshToken,
        })
        localStorage.setItem('auth_token', data.access_token)
        localStorage.setItem('refresh_token', data.refresh_token)
        return data.access_token as string
      } catch {
        return null // the 401 handler below decides what happens next
      }
    })().finally(() => {
      proactiveRefresh = null
    })
  }
  return proactiveRefresh
}

// Request interceptor for adding auth token. An expired access token (24 h) is refreshed
// before the request instead of after a 401, which saved a round trip on every first load.
api.interceptors.request.use(
  async (config) => {
    let token = localStorage.getItem('auth_token')
    if (token && !config.url?.includes('/auth/refresh')) {
      const left = secondsLeft(token)
      if (left !== null && left < 30 && localStorage.getItem('refresh_token')) {
        token = (await refreshBeforeRequest()) ?? token
      }
    }
    if (token) {
      config.headers.Authorization = `Bearer ${token}`
    }
    return config
  },
  (error) => {
    return Promise.reject(error)
  }
)

// Response interceptor for handling errors and token refresh
api.interceptors.response.use(
  (response) => response,
  async (error: AxiosError) => {
    const originalRequest = error.config as InternalAxiosRequestConfig & { _retry?: boolean }

    // If 401 and we haven't retried yet
    if (error.response?.status === 401 && !originalRequest._retry) {
      // Don't retry refresh token endpoint
      if (originalRequest.url?.includes('/auth/refresh')) {
        // Refresh token is invalid, clear everything and redirect to login
        localStorage.removeItem('auth_token')
        localStorage.removeItem('refresh_token')
        localStorage.removeItem('auth-storage')
        clearPersisted()
        window.location.href = '/login'
        return Promise.reject(error)
      }

      if (isRefreshing) {
        // If already refreshing, queue this request
        return new Promise((resolve, reject) => {
          failedQueue.push({ resolve, reject })
        })
          .then((token) => {
            originalRequest.headers.Authorization = `Bearer ${token}`
            return api(originalRequest)
          })
          .catch((err) => Promise.reject(err))
      }

      originalRequest._retry = true
      isRefreshing = true

      try {
        const refreshToken = localStorage.getItem('refresh_token')

        if (!refreshToken) {
          throw new Error('No refresh token available')
        }

        // Call refresh endpoint
        const response = await axios.post(`${API_CONFIG.baseURL}/auth/refresh`, {
          refresh_token: refreshToken,
        })

        const { access_token, refresh_token: newRefreshToken } = response.data

        // Store new tokens
        localStorage.setItem('auth_token', access_token)
        localStorage.setItem('refresh_token', newRefreshToken)

        // Process queued requests
        processQueue(null, access_token)

        // Retry original request with new token
        originalRequest.headers.Authorization = `Bearer ${access_token}`
        return api(originalRequest)
      } catch (refreshError) {
        processQueue(refreshError as Error, null)

        // Clear tokens and redirect to login
        localStorage.removeItem('auth_token')
        localStorage.removeItem('refresh_token')
        localStorage.removeItem('auth-storage')
        clearPersisted()
        window.location.href = '/login'

        return Promise.reject(refreshError)
      } finally {
        isRefreshing = false
      }
    }

    return Promise.reject(error)
  }
)
