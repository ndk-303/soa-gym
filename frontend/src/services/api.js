import axios from 'axios'

const apiClient = axios.create({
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

// Auto-handle 401 Unauthorized (expired or invalid token)
apiClient.interceptors.response.use(
  (response) => response,
  (error) => {
    if (error.response && error.response.status === 401) {
      const url = error.config?.url || ''
      if (!url.includes('/login')) {
        localStorage.removeItem('gym_token')
        localStorage.removeItem('gym_user')
        if (window.location.pathname !== '/login' && window.location.pathname !== '/') {
          window.location.href = '/'
        }
      }
    }
    return Promise.reject(error)
  }
)

export const authApi = {
  login: (credentials) => apiClient.post('/api/users/login', credentials),
  getMe: () => apiClient.get('/api/auth/me'),
}

export const usersApi = {
  getAll: () => apiClient.get('/api/users'),
  getById: (id) => apiClient.get(`/api/users/${id}`),
  create: (data) => apiClient.post('/api/users', data),
  update: (id, data) => apiClient.put(`/api/users/${id}`, data),
  updateRole: (id, role) => apiClient.patch(`/api/users/${id}/role`, { role }),
  delete: (id) => apiClient.delete(`/api/users/${id}`),
}

export const plansApi = {
  getAll: () => apiClient.get('/api/membership-plans'),
  getById: (id) => apiClient.get(`/api/membership-plans/${id}`),
  create: (data) => apiClient.post('/api/membership-plans', data),
  update: (id, data) => apiClient.put(`/api/membership-plans/${id}`, data),
  delete: (id) => apiClient.delete(`/api/membership-plans/${id}`),
}

export const membersApi = {
  ensureOwnProfile: () => apiClient.put('/api/members/me'),
  enroll: (planId) => apiClient.post('/api/members/me/enrollments', { plan_id: planId }),
  getAll: () => apiClient.get('/api/members'),
  getDetailed: () => apiClient.get('/api/composite/members'),
  getById: (id) => apiClient.get(`/api/members/${id}`),
  create: (data) => apiClient.post('/api/members', data),
  update: (id, data) => apiClient.put(`/api/members/${id}`, data),
  delete: (id) => apiClient.delete(`/api/members/${id}`),
}

export const classesApi = {
  getAll: () => apiClient.get('/api/gym-classes'),
  getDetailed: () => apiClient.get('/api/composite/classes'),
  getById: (id) => apiClient.get(`/api/gym-classes/${id}`),
  create: (data) => apiClient.post('/api/gym-classes', data),
  update: (id, data) => apiClient.put(`/api/gym-classes/${id}`, data),
  delete: (id) => apiClient.delete(`/api/gym-classes/${id}`),
}

export const slotsApi = {
  getAll: () => apiClient.get('/api/class-slots'),
  getDetailed: () => apiClient.get('/api/composite/slots'),
  getById: (id) => apiClient.get(`/api/class-slots/${id}`),
  create: (data) => apiClient.post('/api/class-slots', data),
  update: (id, data) => apiClient.put(`/api/class-slots/${id}`, data),
  delete: (id) => apiClient.delete(`/api/class-slots/${id}`),
}

export const bookingsApi = {
  getAll: () => apiClient.get('/api/bookings'),
  getDetailed: () => apiClient.get('/api/composite/bookings'),
  getById: (id) => apiClient.get(`/api/bookings/${id}`),
  create: (data) => apiClient.post('/api/bookings', data),
  update: (id, data) => apiClient.put(`/api/bookings/${id}`, data),
  delete: (id) => apiClient.delete(`/api/bookings/${id}`),
}

export const invoicesApi = {
  getAll: () => apiClient.get('/api/invoices'),
  getDetailed: () => apiClient.get('/api/composite/invoices'),
  getById: (id) => apiClient.get(`/api/invoices/${id}`),
  create: (data) => apiClient.post('/api/invoices', data),
  update: (id, data) => apiClient.put(`/api/invoices/${id}`, data),
  delete: (id) => apiClient.delete(`/api/invoices/${id}`),
}

export const paymentsApi = {
  getAll: () => apiClient.get('/api/payments'),
  getDetailed: () => apiClient.get('/api/composite/payments'),
  getById: (id) => apiClient.get(`/api/payments/${id}`),
  create: (data) => apiClient.post('/api/payments', data),
  update: (id, data) => apiClient.put(`/api/payments/${id}`, data),
  delete: (id) => apiClient.delete(`/api/payments/${id}`),
}

export const vnpayApi = {
  createPaymentUrl: (invoiceId) => apiClient.post('/api/payments/vnpay/create', { invoice_id: invoiceId }),
}

export const attendanceApi = {
  getAll: () => apiClient.get('/api/attendance'),
  getDetailed: () => apiClient.get('/api/composite/attendance'),
  getById: (id) => apiClient.get(`/api/attendance/${id}`),
  create: (data) => apiClient.post('/api/attendance', data),
  update: (id, data) => apiClient.put(`/api/attendance/${id}`, data),
  delete: (id) => apiClient.delete(`/api/attendance/${id}`),
}

export const compositeApi = {
  getBookings: () => apiClient.get('/api/composite/bookings'),
  getInvoices: () => apiClient.get('/api/composite/invoices'),
  getPayments: () => apiClient.get('/api/composite/payments'),
  getAttendance: () => apiClient.get('/api/composite/attendance'),
  getClasses: () => apiClient.get('/api/composite/classes'),
  getMembers: () => apiClient.get('/api/composite/members'),
  getSlots: () => apiClient.get('/api/composite/slots'),
}

export default apiClient
