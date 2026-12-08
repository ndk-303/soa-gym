import { createContext, useContext, useEffect, useState } from 'react'
import { authApi } from '../services/api'

const AuthContext = createContext(null)

export function AuthProvider({ children }) {
  const [token, setToken] = useState(() => localStorage.getItem('gym_token') || null)
  const [user, setUser] = useState(() => {
    try {
      const saved = localStorage.getItem('gym_user')
      return saved ? JSON.parse(saved) : null
    } catch {
      return null
    }
  })
  const [loading, setLoading] = useState(false)
  const [sessionExpired, setSessionExpired] = useState(false)

  useEffect(() => {
    const expireSession = () => {
      setToken(null)
      setUser(null)
      setSessionExpired(true)
    }
    window.addEventListener('gym-session-expired', expireSession)
    return () => window.removeEventListener('gym-session-expired', expireSession)
  }, [])

  const applyAuthSession = (data) => {
    const { access_token, user: userData } = data
    localStorage.setItem('gym_token', access_token)
    localStorage.setItem('gym_user', JSON.stringify(userData))
    setToken(access_token)
    setUser(userData)
    setSessionExpired(false)
    return userData
  }

  const login = async (email, password) => {
    setLoading(true)
    try {
      const response = await authApi.login({ email, password })
      return applyAuthSession(response.data)
    } finally {
      setLoading(false)
    }
  }

  const register = async (email, fullName, password) => {
    setLoading(true)
    try {
      const response = await authApi.register({
        email,
        full_name: fullName,
        password,
      })
      return applyAuthSession(response.data)
    } finally {
      setLoading(false)
    }
  }

  const logout = () => {
    localStorage.removeItem('gym_token')
    localStorage.removeItem('gym_user')
    setToken(null)
    setUser(null)
  }

  const updateUserSession = (updatedUser, newToken) => {
    if (updatedUser) {
      setUser((prev) => {
        const merged = { ...prev, ...updatedUser }
        localStorage.setItem('gym_user', JSON.stringify(merged))
        return merged
      })
    }
    if (newToken) {
      localStorage.setItem('gym_token', newToken)
      setToken(newToken)
    }
  }

  const refreshProfile = async () => {
    try {
      const res = await authApi.getMe()
      if (res.data) {
        updateUserSession(res.data)
      }
    } catch (err) {
      console.warn('Failed to refresh user profile:', err)
    }
  }

  const isAuthenticated = Boolean(token && user)
  const isAdmin = user?.role === 'admin'
  const isTrainer = user?.role === 'trainer'
  const isMember = user?.role === 'member' || user?.role === 'user' || (!isAdmin && !isTrainer)

  return (
    <AuthContext.Provider
      value={{
        token,
        user,
        loading,
        sessionExpired,
        isAuthenticated,
        isAdmin,
        isTrainer,
        isMember,
        login,
        register,
        logout,
        updateUserSession,
        refreshProfile,
      }}
    >
      {children}
    </AuthContext.Provider>
  )
}

export function useAuth() {
  const context = useContext(AuthContext)
  if (!context) {
    throw new Error('useAuth must be used within an AuthProvider')
  }
  return context
}
