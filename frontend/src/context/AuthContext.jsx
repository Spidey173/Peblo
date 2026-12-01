import { createContext, useContext, useState, useCallback, useEffect } from 'react'
import {
  authApi,
  broadcastAuthCleared,
  clearAuthMemory,
  setAccessToken,
  tryRefreshAccessToken,
} from '@/services/api'

const AuthContext = createContext(null)

function extractAuthError(err, fallback) {
  const detail = err.response?.data?.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) return detail.map((d) => d.msg).join(', ')
  return fallback
}

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null)
  const [isLoading, setIsLoading] = useState(false)
  const [isInitializing, setIsInitializing] = useState(true)

  // Hydrate session on boot via HttpOnly refresh cookie -> in-memory access token
  useEffect(() => {
    let mounted = true
    async function bootstrapSession() {
      try {
        const token = await tryRefreshAccessToken()
        if (token && mounted) {
          const me = await authApi.me()
          if (mounted) setUser(me)
        }
      } catch {
        clearAuthMemory()
      } finally {
        if (mounted) setIsInitializing(false)
      }
    }
    bootstrapSession()
    return () => {
      mounted = false
    }
  }, [])

  const persistSession = useCallback((userData, accessToken) => {
    setAccessToken(accessToken)
    setUser(userData)
  }, [])

  const authenticate = useCallback(async (requestFn, fallbackError) => {
    setIsLoading(true)
    try {
      const data = await requestFn()
      persistSession(data.user, data.access_token)
      return { success: true }
    } catch (err) {
      return { success: false, error: extractAuthError(err, fallbackError) }
    } finally {
      setIsLoading(false)
    }
  }, [persistSession])

  const login = useCallback(
    (email, password) => authenticate(() => authApi.login({ email, password }), 'Login failed'),
    [authenticate]
  )

  const signup = useCallback(
    (payload) => authenticate(() => authApi.signup(payload), 'Signup failed'),
    [authenticate]
  )

  const logout = useCallback(async () => {
    try {
      await authApi.logout()
    } catch {
      // Best-effort server-side cookie & family revocation
    }
    broadcastAuthCleared()
    setUser(null)
    window.location.href = '/login'
  }, [])

  const refreshUser = useCallback(async () => {
    try {
      const data = await authApi.me()
      setUser(data)
    } catch {
      void logout()
    }
  }, [logout])

  return (
    <AuthContext.Provider
      value={{
        user,
        isLoading,
        isInitializing,
        login,
        signup,
        logout,
        refreshUser,
        isAuthenticated: !!user,
      }}
    >
      {children}
    </AuthContext.Provider>
  )
}

export function useAuth() {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth must be used within AuthProvider')
  return ctx
}
