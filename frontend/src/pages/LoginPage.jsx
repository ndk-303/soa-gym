import { useState } from 'react'
import { useAuth } from '../context/AuthContext'

export default function LoginPage() {
  const { login, register, loading, sessionExpired } = useAuth()
  const [mode, setMode] = useState('login') // 'login' | 'register'
  const [fullName, setFullName] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [error, setError] = useState(() => sessionExpired ? 'Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.' : '')

  const switchMode = (nextMode) => {
    setMode(nextMode)
    setError('')
    setPassword('')
    setConfirmPassword('')
  }

  const handleSubmit = async (e) => {
    e.preventDefault()
    setError('')
    const cleanEmail = email.trim()

    if (mode === 'register') {
      const cleanName = fullName.trim()
      if (!cleanName) {
        setError('Vui lòng nhập họ và tên.')
        return
      }
      if (!cleanEmail || !cleanEmail.includes('@') || !cleanEmail.includes('.')) {
        setError('Vui lòng nhập địa chỉ email hợp lệ.')
        return
      }
      if (!password || password.length < 6) {
        setError('Mật khẩu phải có ít nhất 6 ký tự.')
        return
      }
      if (password !== confirmPassword) {
        setError('Mật khẩu xác nhận không khớp.')
        return
      }
      try {
        await register(cleanEmail, cleanName, password)
      } catch (err) {
        setError(err.message || 'Đăng ký không thành công. Vui lòng thử lại.')
      }
      return
    }

    if (!cleanEmail || !password) {
      setError('Vui lòng nhập đầy đủ Email và Mật khẩu.')
      return
    }

    try {
      await login(cleanEmail, password)
    } catch (err) {
      setError(err.message || 'Đăng nhập không thành công. Vui lòng thử lại.')
    }
  }

  return (
    <div
      className="d-flex align-items-center justify-content-center min-vh-100 p-3"
      style={{ backgroundColor: 'var(--page-background)' }}
    >
      <div
        style={{
          maxWidth: '420px',
          width: '100%',
          borderRadius: 'var(--radius-md)',
          backgroundColor: 'var(--surface)',
          border: '1px solid var(--border-color)',
          boxShadow: 'var(--shadow-md)',
          overflow: 'hidden',
        }}
      >
        <div className="pt-4 pb-2 px-4 text-center">
          <div
            className="d-inline-flex align-items-center justify-content-center mb-2"
            style={{
              width: '56px',
              height: '56px',
              borderRadius: 'var(--radius-sm)',
              background: 'var(--color-primary-subtle)',
              border: '1px solid var(--color-primary-border)',
            }}
          >
            <img src="/logo.svg" alt="SOA Gym Center" style={{ width: '34px', height: '34px' }} />
          </div>
          <h1 className="fw-bold mb-1" style={{ fontSize: '26px', color: 'var(--text-primary)', letterSpacing: '-0.025em' }}>
            SOA Gym Center
          </h1>
          <p className="mb-0" style={{ color: 'var(--text-secondary)', fontSize: '14px' }}>
            Hệ thống Quản lý Vận hành Phòng Gym
          </p>
        </div>

        <div className="p-4 pt-3">
          <div className="d-flex gap-2 p-1 mb-3" style={{ background: 'var(--page-background)', borderRadius: 'var(--radius-sm)', border: '1px solid var(--border-color)' }}>
            <button
              type="button"
              onClick={() => switchMode('login')}
              className={`btn btn-sm flex-fill fw-semibold border-0 ${mode === 'login' ? 'bg-white text-primary shadow-sm' : 'text-secondary'}`}
              style={{ borderRadius: 'var(--radius-sm)', padding: '7px 12px' }}
            >
              Đăng nhập
            </button>
            <button
              type="button"
              onClick={() => switchMode('register')}
              className={`btn btn-sm flex-fill fw-semibold border-0 ${mode === 'register' ? 'bg-white text-primary shadow-sm' : 'text-secondary'}`}
              style={{ borderRadius: 'var(--radius-sm)', padding: '7px 12px' }}
            >
              Đăng ký tài khoản
            </button>
          </div>

          {error && (
            <div className="management-error mb-3" role="alert">
              <i className="bi bi-exclamation-triangle-fill flex-shrink-0"></i>
              <div>{error}</div>
            </div>
          )}

          <form onSubmit={handleSubmit}>
            {mode === 'register' && (
              <div className="mb-3">
                <label htmlFor="register-full-name" className="form-label small fw-semibold" style={{ color: 'var(--text-secondary)' }}>
                  Họ và tên
                </label>
                <div className="input-group">
                  <span className="input-group-text bg-white border-end-0" style={{ color: 'var(--text-muted)' }}>
                    <i className="bi bi-person"></i>
                  </span>
                  <input
                    id="register-full-name"
                    type="text"
                    className="form-control border-start-0 ps-0"
                    placeholder="Nguyễn Văn An"
                    value={fullName}
                    onChange={(e) => setFullName(e.target.value)}
                    autoComplete="name"
                    required
                  />
                </div>
              </div>
            )}

            <div className="mb-3">
              <label htmlFor="login-email" className="form-label small fw-semibold" style={{ color: 'var(--text-secondary)' }}>
                Email {mode === 'login' ? 'đăng nhập' : ''}
              </label>
              <div className="input-group">
                <span className="input-group-text bg-white border-end-0" style={{ color: 'var(--text-muted)' }}>
                  <i className="bi bi-envelope"></i>
                </span>
                <input
                  id="login-email"
                  type="email"
                  className="form-control border-start-0 ps-0"
                  placeholder="name@gym.com"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  autoComplete="email"
                  required
                />
              </div>
            </div>

            <div className={mode === 'register' ? 'mb-3' : 'mb-4'}>
              <label htmlFor="login-password" className="form-label small fw-semibold" style={{ color: 'var(--text-secondary)' }}>
                Mật khẩu
              </label>
              <div className="input-group">
                <span className="input-group-text bg-white border-end-0" style={{ color: 'var(--text-muted)' }}>
                  <i className="bi bi-lock"></i>
                </span>
                <input
                  id="login-password"
                  type={showPassword ? 'text' : 'password'}
                  className="form-control border-start-0 ps-0"
                  placeholder="••••••••"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  autoComplete={mode === 'register' ? 'new-password' : 'current-password'}
                  required
                />
                <button
                  type="button"
                  className="btn bg-white border border-start-0 shadow-none"
                  style={{ color: 'var(--text-muted)', minWidth: '44px' }}
                  onClick={() => setShowPassword((visible) => !visible)}
                  aria-label={showPassword ? 'Ẩn mật khẩu' : 'Hiện mật khẩu'}
                  title={showPassword ? 'Ẩn mật khẩu' : 'Hiện mật khẩu'}
                >
                  <i className={`bi ${showPassword ? 'bi-eye-slash' : 'bi-eye'}`} aria-hidden="true"></i>
                </button>
              </div>
            </div>

            {mode === 'register' && (
              <div className="mb-4">
                <label htmlFor="register-confirm-password" className="form-label small fw-semibold" style={{ color: 'var(--text-secondary)' }}>
                  Xác nhận mật khẩu
                </label>
                <div className="input-group">
                  <span className="input-group-text bg-white border-end-0" style={{ color: 'var(--text-muted)' }}>
                    <i className="bi bi-shield-lock"></i>
                  </span>
                  <input
                    id="register-confirm-password"
                    type={showPassword ? 'text' : 'password'}
                    className="form-control border-start-0 ps-0"
                    placeholder="Nhập lại mật khẩu"
                    value={confirmPassword}
                    onChange={(e) => setConfirmPassword(e.target.value)}
                    autoComplete="new-password"
                    required
                  />
                </div>
              </div>
            )}

            <button
              type="submit"
              className="management-primary-button w-100 justify-content-center py-2"
              disabled={loading}
              style={{ minHeight: '42px', fontSize: '14px' }}
            >
              {loading ? (
                <>
                  <span className="spinner-border spinner-border-sm me-2" role="status" aria-hidden="true"></span>
                  {mode === 'register' ? 'Đang tạo tài khoản...' : 'Đang xác thực...'}
                </>
              ) : (
                <>
                  <i className={`bi ${mode === 'register' ? 'bi-person-plus' : 'bi-box-arrow-in-right'} me-2`}></i>
                  {mode === 'register' ? 'Tạo tài khoản & Đăng nhập' : 'Đăng nhập'}
                </>
              )}
            </button>
          </form>
        </div>
      </div>
    </div>
  )
}
