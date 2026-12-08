import axios from 'axios'

const API_BASE_URL = '/api'

const apiClient = axios.create({
  baseURL: API_BASE_URL,
  headers: {
    'Content-Type': 'application/json',
  },
})

// Attach JWT token to all requests if available
apiClient.interceptors.request.use((config) => {
  const token = localStorage.getItem('gym_token')
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})
const messages = {
  'Invalid email or password': 'Email hoặc mật khẩu không đúng. Vui lòng kiểm tra lại.',
  'Account is deactivated': 'Tài khoản đã bị vô hiệu hóa. Vui lòng liên hệ quản trị viên.',
  'Email already exists': 'Email đã được sử dụng. Vui lòng chọn email khác.',
  'Membership Plan with this name already exists': 'Tên gói tập đã tồn tại. Vui lòng chọn tên khác.',
  'Member with this user_id or email already exists': 'Tài khoản hoặc email đã có hồ sơ hội viên. Vui lòng kiểm tra lại.',
  'Trainer already has an active slot scheduled at this time': 'Huấn luyện viên đã có ca tập vào thời gian này. Vui lòng chọn thời gian khác.',
  'current_bookings cannot exceed max_capacity': 'Số chỗ đã đặt không được vượt quá sức chứa.',
  'amount_paid cannot exceed invoice amount': 'Số tiền đã thanh toán không được vượt quá tổng hóa đơn.',
  'Registration invoices are managed by VNPay': 'Hóa đơn đăng ký được quản lý qua VNPay và không thể chỉnh sửa hoặc xóa tại đây.',
}

const fieldNames = {
  email: 'email', password: 'mật khẩu', full_name: 'họ và tên', name: 'tên',
  user_id: 'tài khoản', member_id: 'hội viên', membership_plan_id: 'gói tập',
  plan_id: 'gói tập', duration_days: 'thời hạn', price: 'giá', category: 'loại lớp',
  trainer_id: 'huấn luyện viên', class_id: 'lớp học', slot_id: 'ca tập',
  start_time: 'thời gian bắt đầu', max_capacity: 'sức chứa', current_bookings: 'số chỗ đã đặt',
  waitlist_position: 'vị trí hàng chờ', invoice_id: 'hóa đơn', amount: 'số tiền',
  amount_paid: 'số tiền đã thanh toán', payment_method: 'phương thức thanh toán',
  notes: 'ghi chú', status: 'trạng thái',
}

export function getErrorMessage(error) {
  const status = error?.response?.status
  const detail = error?.response?.data?.detail
  const login = error?.config?.url?.includes('/login')
  if (!error?.response) return 'Không thể kết nối máy chủ. Vui lòng kiểm tra kết nối và thử lại.'
  if (status === 401) return login
    ? 'Email hoặc mật khẩu không đúng. Vui lòng kiểm tra lại.'
    : 'Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.'
  if (status === 422) {
    const fields = Array.isArray(detail)
      ? [...new Set(detail.map((item) => {
          const field = Array.isArray(item?.loc) ? item.loc.at(-1) : null
          return fieldNames[field] || null
        }).filter(Boolean))]
      : []
    return fields.length
      ? `Dữ liệu chưa hợp lệ tại: ${fields.join(', ')}. Vui lòng kiểm tra và thử lại.`
      : 'Dữ liệu chưa hợp lệ. Vui lòng kiểm tra các trường và thử lại.'
  }
  if (status >= 500) return 'Máy chủ đang gặp sự cố. Vui lòng thử lại sau.'
  if (typeof detail === 'string') {
    if (messages[detail]) return messages[detail]
    if (/[À-ỹ]/.test(detail)) return detail
  }
  if (status === 403) return 'Bạn không có quyền thực hiện thao tác này. Vui lòng liên hệ quản trị viên.'
  if (status === 404) return 'Không tìm thấy dữ liệu. Vui lòng tải lại và thử lại.'
  if (status === 409) return 'Dữ liệu bị trùng hoặc đang được sử dụng. Vui lòng kiểm tra lại.'
  if (status === 429) return 'Có quá nhiều yêu cầu. Vui lòng đợi rồi thử lại.'
  return 'Không thể thực hiện yêu cầu. Vui lòng kiểm tra dữ liệu và thử lại.'
}

export function displayMessage(value) {
  if (typeof value === 'string') return value
  if (value?.response || value instanceof Error) return getErrorMessage(value)
  return 'Không thể thực hiện yêu cầu. Vui lòng kiểm tra dữ liệu và thử lại.'
}


// Auto-handle 401 Unauthorized (expired or invalid token)
apiClient.interceptors.response.use(
  (response) => response,
  (error) => {
    if (error.response?.status === 401 && !error.config?.url?.includes('/login')) {
      const requestToken = error.config?.headers?.Authorization?.replace(/^Bearer /, '')
      if (requestToken && requestToken === localStorage.getItem('gym_token')) {
        localStorage.removeItem('gym_token')
        localStorage.removeItem('gym_user')
        window.dispatchEvent(new Event('gym-session-expired'))
      }
    }
    error.message = getErrorMessage(error)
    if (error.response?.data && typeof error.response.data === 'object') {
      error.response.data.detail = error.message
    }
    return Promise.reject(error)
  }
)

export const authApi = {
  login: (credentials) => apiClient.post('/users/login', credentials),
  register: (data) => apiClient.post('/auth/register', data),
  getMe: () => apiClient.get('/auth/me'),
}

export const usersApi = {
  getAll: () => apiClient.get('/users'),
  getById: (id) => apiClient.get(`/users/${id}`),
  create: (data) => apiClient.post('/users', data),
  update: (id, data) => apiClient.put(`/users/${id}`, data),
  updateRole: (id, role) => apiClient.patch(`/users/${id}/role`, { role }),
  delete: (id) => apiClient.delete(`/users/${id}`),
}

export const plansApi = {
  getAll: () => apiClient.get('/membership-plans'),
  getById: (id) => apiClient.get(`/membership-plans/${id}`),
  create: (data) => apiClient.post('/membership-plans', data),
  update: (id, data) => apiClient.put(`/membership-plans/${id}`, data),
  delete: (id) => apiClient.delete(`/membership-plans/${id}`),
}

export const membersApi = {
  getAll: () => apiClient.get('/members'),
  getDetailed: () => apiClient.get('/composite/members'),
  getById: (id) => apiClient.get(`/members/${id}`),
  create: (data) => apiClient.post('/members', data),
  createWithAccount: (data) => apiClient.post('/composite/members', data),
  update: (id, data) => apiClient.put(`/members/${id}`, data),
  delete: (id) => apiClient.delete(`/members/${id}`),
}

export const classesApi = {
  getAll: () => apiClient.get('/gym-classes'),
  getDetailed: () => apiClient.get('/composite/classes'),
  getById: (id) => apiClient.get(`/gym-classes/${id}`),
  create: (data) => apiClient.post('/gym-classes', data),
  update: (id, data) => apiClient.put(`/gym-classes/${id}`, data),
  delete: (id) => apiClient.delete(`/gym-classes/${id}`),
}

export const slotsApi = {
  getAll: () => apiClient.get('/class-slots'),
  getDetailed: () => apiClient.get('/composite/slots'),
  getById: (id) => apiClient.get(`/class-slots/${id}`),
  create: (data) => apiClient.post('/class-slots', data),
  update: (id, data) => apiClient.put(`/class-slots/${id}`, data),
  delete: (id) => apiClient.delete(`/class-slots/${id}`),
}

export const bookingsApi = {
  getAll: () => apiClient.get('/bookings'),
  getDetailed: () => apiClient.get('/composite/bookings'),
  getById: (id) => apiClient.get(`/bookings/${id}`),
  create: (data) => apiClient.post('/bookings', data),
  update: (id, data) => apiClient.put(`/bookings/${id}`, data),
  delete: (id) => apiClient.delete(`/bookings/${id}`),
}

export const invoicesApi = {
  getAll: () => apiClient.get('/invoices'),
  getDetailed: () => apiClient.get('/composite/invoices'),
  getById: (id) => apiClient.get(`/invoices/${id}`),
  create: (data) => apiClient.post('/invoices', data),
  update: (id, data) => apiClient.put(`/invoices/${id}`, data),
  delete: (id) => apiClient.delete(`/invoices/${id}`),
}

export const paymentsApi = {
  getAll: () => apiClient.get('/payments'),
  getDetailed: () => apiClient.get('/composite/payments'),
  getById: (id) => apiClient.get(`/payments/${id}`),
  create: (data) => apiClient.post('/payments', data),
  update: (id, data) => apiClient.put(`/payments/${id}`, data),
  delete: (id) => apiClient.delete(`/payments/${id}`),
}

export const vnpayApi = {
  register: (memberId, planId) =>
    apiClient.post('/payments/vnpay/register', { member_id: memberId, plan_id: planId }),
  activateMembership: (invoiceId) =>
    apiClient.post(`/payments/vnpay/activate/${invoiceId}`),
  createPaymentUrl: (invoiceId, amount) =>
    apiClient.post(
      '/payments/vnpay/create',
      amount ? { invoice_id: invoiceId, amount } : { invoice_id: invoiceId }
    ),
}

export const attendanceApi = {
  getAll: () => apiClient.get('/attendance'),
  getDetailed: () => apiClient.get('/composite/attendance'),
  getById: (id) => apiClient.get(`/attendance/${id}`),
  create: (data) => apiClient.post('/attendance', data),
  update: (id, data) => apiClient.put(`/attendance/${id}`, data),
  delete: (id) => apiClient.delete(`/attendance/${id}`),
}

export const compositeApi = {
  getBookings: () => apiClient.get('/composite/bookings'),
  getInvoices: () => apiClient.get('/composite/invoices'),
  getPayments: () => apiClient.get('/composite/payments'),
  getAttendance: () => apiClient.get('/composite/attendance'),
  getClasses: () => apiClient.get('/composite/classes'),
  getMembers: () => apiClient.get('/composite/members'),
  getSlots: () => apiClient.get('/composite/slots'),
}

export default apiClient
