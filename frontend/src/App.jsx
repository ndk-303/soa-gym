import { useState, useEffect, useCallback, useRef, lazy, Suspense } from 'react'
import { AuthProvider, useAuth } from './context/AuthContext'
import { ToastProvider, useToast } from './context/ToastContext'
import Navbar from './components/Navbar'
import Sidebar from './components/Sidebar'
import LoadingSpinner from './components/LoadingSpinner'
import { resolveCurrentMember } from './utils/memberSession'

// Lazy-loaded Admin and Auth Pages
const LoginPage = lazy(() => import('./pages/LoginPage'))
const Dashboard = lazy(() => import('./pages/Dashboard'))
const UsersPage = lazy(() => import('./pages/UsersPage'))
const MembersPage = lazy(() => import('./pages/MembersPage'))
const PlansPage = lazy(() => import('./pages/PlansPage'))
const ClassesPage = lazy(() => import('./pages/ClassesPage'))
const SlotsPage = lazy(() => import('./pages/SlotsPage'))
const BookingsPage = lazy(() => import('./pages/BookingsPage'))
const AttendancePage = lazy(() => import('./pages/AttendancePage'))
const InvoicesPage = lazy(() => import('./pages/InvoicesPage'))
const PaymentsPage = lazy(() => import('./pages/PaymentsPage'))

// Lazy-loaded Member Portal Pages
const MemberDashboard = lazy(() => import('./pages/member/MemberDashboard'))
const MemberPlansPage = lazy(() => import('./pages/member/MemberPlansPage'))
const MemberClassesPage = lazy(() => import('./pages/member/MemberClassesPage'))
const MemberHistoryPage = lazy(() => import('./pages/member/MemberHistoryPage'))

// Lazy-loaded Trainer Portal Pages
const TrainerDashboard = lazy(() => import('./pages/trainer/TrainerDashboard'))
const TrainerSchedulePage = lazy(() => import('./pages/trainer/TrainerSchedulePage'))
const TrainerClassesPage = lazy(() => import('./pages/trainer/TrainerClassesPage'))
const TrainerTraineesPage = lazy(() => import('./pages/trainer/TrainerTraineesPage'))
const TrainerAttendancePage = lazy(() => import('./pages/trainer/TrainerAttendancePage'))

const MEMBER_TABS = ['dashboard', 'plans', 'classes', 'history']
const TRAINER_TABS = ['dashboard', 'schedule', 'classes', 'trainees', 'attendance']

function MainLayout() {
  const { isAuthenticated, isAdmin, isTrainer, user } = useAuth()
  const toast = useToast()
  const toastRef = useRef(toast)
  toastRef.current = toast
  const [activeTab, setActiveTab] = useState(() => {
    const params = new URLSearchParams(window.location.search)
    return params.get('tab') || 'dashboard'
  })
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const [currentMember, setCurrentMember] = useState(null)
  const [memberLoading, setMemberLoading] = useState(false)
  const [memberError, setMemberError] = useState(null)

  // Handle VNPay Sandbox redirect result once authenticated
  useEffect(() => {
    if (!isAuthenticated) return
    const params = new URLSearchParams(window.location.search)
    const vnpayStatus = params.get('vnpay_status')
    if (!vnpayStatus) return

    const invId = params.get('invoice_id')
    const code = params.get('code')
    if (vnpayStatus === 'success') {
      toastRef.current.success(invId ? `Thanh toán VNPay thành công cho Hóa đơn #${invId}!` : 'Thanh toán VNPay thành công!')
    } else if (vnpayStatus === 'activation_pending') {
      toastRef.current.error('Đã thanh toán nhưng gói tập chưa được kích hoạt. Vào Lịch sử giao dịch để thử kích hoạt lại; không thanh toán lại.')
    } else if (vnpayStatus === 'invalid_signature') {
      toastRef.current.error('Chữ ký xác thực VNPay không hợp lệ, giao dịch không được ghi nhận.')
    } else if (code === '24') {
      toastRef.current.error('Giao dịch thanh toán VNPay đã bị hủy.')
    } else if (code === 'invoice_cancelled' || code === 'invoice_changed' || code === 'invalid_amount') {
      toastRef.current.error('Không thể ghi nhận giao dịch vì hóa đơn đã thay đổi hoặc bị hủy. Nếu tài khoản đã bị trừ tiền, không thanh toán lại và liên hệ phòng tập.')
    } else {
      toastRef.current.error(`Thanh toán VNPay không thành công (Mã lỗi: ${code || '99'}).`)
    }
    window.history.replaceState({}, '', window.location.pathname)
  }, [isAuthenticated])

  const loadCurrentMember = useCallback(async () => {
    if (!user) return
    setMemberLoading(true)
    setMemberError(null)
    try {
      const member = await resolveCurrentMember(user)
      if (!member) throw new Error('Không tìm thấy hồ sơ hội viên')
      setCurrentMember(member)
      return member
    } catch {
      setCurrentMember(null)
      setMemberError('Không thể tải hồ sơ hội viên. Vui lòng thử lại.')
      return null
    } finally {
      setMemberLoading(false)
    }
  }, [user])

  useEffect(() => {
    if (isAuthenticated && !isAdmin && !isTrainer) {
      loadCurrentMember()
    }
  }, [isAuthenticated, isAdmin, isTrainer, loadCurrentMember])

  // Redirect to valid tab for current role (map VNPay return 'payments' -> 'history' for members)
  useEffect(() => {
    if (isTrainer && !TRAINER_TABS.includes(activeTab)) {
      setActiveTab('dashboard')
    } else if (!isAdmin && !isTrainer && !MEMBER_TABS.includes(activeTab)) {
      setActiveTab(activeTab === 'payments' ? 'history' : 'dashboard')
    }
  }, [isAdmin, isTrainer, activeTab])

  if (!isAuthenticated) {
    return (
      <Suspense fallback={<LoadingSpinner message="Đang tải trang đăng nhập..." />}>
        <LoginPage />
      </Suspense>
    )
  }

  const handleTabChange = (tab) => {
    if (isTrainer && !TRAINER_TABS.includes(tab)) return
    if (!isAdmin && !isTrainer && !MEMBER_TABS.includes(tab)) return
    setActiveTab(tab)
    setSidebarOpen(false)
  }

  const renderContent = () => {
    // Trainer Portal rendering
    if (isTrainer) {
      switch (activeTab) {
        case 'dashboard':
          return <TrainerDashboard onTabChange={handleTabChange} />
        case 'schedule':
          return <TrainerSchedulePage />
        case 'classes':
          return <TrainerClassesPage />
        case 'trainees':
          return <TrainerTraineesPage />
        case 'attendance':
          return <TrainerAttendancePage />
        default:
          return <TrainerDashboard onTabChange={handleTabChange} />
      }
    }

    // Member Portal rendering
    if (!isAdmin) {
      switch (activeTab) {
        case 'dashboard':
          return (
            <MemberDashboard
              onTabChange={handleTabChange}
              currentMember={currentMember}
              memberLoading={memberLoading}
              onMemberRefresh={loadCurrentMember}
            />
          )
        case 'plans':
          return (
            <MemberPlansPage
              currentMember={currentMember}
              onMemberRefresh={loadCurrentMember}
              onTabChange={handleTabChange}
            />
          )
        case 'classes':
          return <MemberClassesPage currentMember={currentMember} />
        case 'history':
          return <MemberHistoryPage currentMember={currentMember} onMemberRefresh={loadCurrentMember} />
        default:
          return (
            <MemberDashboard
              onTabChange={handleTabChange}
              currentMember={currentMember}
              memberLoading={memberLoading}
              onMemberRefresh={loadCurrentMember}
            />
          )
      }
    }

    // Admin rendering
    switch (activeTab) {
      case 'dashboard':
        return <Dashboard onTabChange={handleTabChange} />
      case 'users':
        return <UsersPage />
      case 'members':
        return <MembersPage />
      case 'plans':
        return <PlansPage />
      case 'classes':
        return <ClassesPage />
      case 'slots':
        return <SlotsPage />
      case 'bookings':
        return <BookingsPage />
      case 'attendance':
        return <AttendancePage />
      case 'invoices':
        return <InvoicesPage />
      case 'payments':
        return <PaymentsPage />
      default:
        return <Dashboard onTabChange={handleTabChange} />
    }
  }

  return (
    <div className="app-shell">
      <Navbar activeTab={activeTab} onMenuToggle={() => setSidebarOpen((open) => !open)} />

      <div className="app-body">
        <Sidebar activeTab={activeTab} onTabChange={handleTabChange} isOpen={sidebarOpen} />
        {sidebarOpen && (
          <button
            className="sidebar-backdrop"
            aria-label="Đóng menu"
            onClick={() => setSidebarOpen(false)}
          />
        )}

        <main className="app-main">
          <div className="app-content">
            {memberError && !isAdmin && !isTrainer && (
              <div className="management-error" role="alert">
                <span>{memberError}</span>{' '}
                <button type="button" className="management-secondary-button" onClick={loadCurrentMember} disabled={memberLoading}>
                  Thử lại
                </button>
              </div>
            )}
            <Suspense fallback={<LoadingSpinner message="Đang tải dữ liệu phân hệ..." />}>
              {renderContent()}
            </Suspense>
          </div>
        </main>
      </div>
    </div>
  )
}

export default function App() {
  return (
    <AuthProvider>
      <ToastProvider>
        <MainLayout />
      </ToastProvider>
    </AuthProvider>
  )
}
