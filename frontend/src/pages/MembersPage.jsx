import { useState, useEffect, useMemo } from 'react'
import { membersApi, usersApi, plansApi } from '../services/api'
import StatusBadge from '../components/StatusBadge'
import { ActionMenu, ManagementHeader, ManagementTable, ManagementFilterBar, ManagementModal } from '../components/ManagementUI'
import { formatVnd } from '../components/managementUtils'
import ConfirmDialog from '../components/ConfirmDialog'
import { useToast } from '../context/ToastContext'

export default function MembersPage() {
  const toast = useToast()
  const [members, setMembers] = useState([])
  const [users, setUsers] = useState([])
  const [plans, setPlans] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)

  const [searchTerm, setSearchTerm] = useState('')
  const [statusFilter, setStatusFilter] = useState('all')

  const [deleteConfirm, setDeleteConfirm] = useState({ isOpen: false, id: null, loading: false })

  const [showModal, setShowModal] = useState(false)
  const [editingId, setEditingId] = useState(null)
  const [createMode, setCreateMode] = useState('create') // 'create' | 'link'
  const [formData, setFormData] = useState({
    user_id: '',
    full_name: '',
    email: '',
    password: '',
    status: 'active',
    membership_plan_id: '',
  })
  const [submitting, setSubmitting] = useState(false)
  const [formError, setFormError] = useState(null)

  useEffect(() => {
    fetchData()
  }, [])

  async function fetchData() {
    setLoading(true)
    setError(null)
    try {
      const [membersRes, usersRes, plansRes] = await Promise.all([
        membersApi.getDetailed(),
        usersApi.getAll(),
        plansApi.getAll(),
      ])
      setMembers(membersRes.data)
      setUsers(usersRes.data)
      setPlans(plansRes.data)
    } catch (err) {
      setError(err.message || 'Không thể tải danh sách hội viên. Vui lòng thử lại.')
    } finally {
      setLoading(false)
    }
  }

  const handleOpenAdd = () => {
    setEditingId(null)
    const assignedUserIds = new Set(members.map((m) => Number(m.user_id)))
    const eligibleUsers = users.filter((u) => (u.role === 'member' || u.role === 'user') && !assignedUserIds.has(Number(u.id)))
    const defaultUser = eligibleUsers[0] || null

    setCreateMode(defaultUser ? 'link' : 'create')
    setFormData({
      user_id: defaultUser ? defaultUser.id : '',
      full_name: defaultUser?.full_name || '',
      email: defaultUser ? defaultUser.email : '',
      password: '',
      status: 'active',
      membership_plan_id: plans.length > 0 ? plans[0].id : '',
    })
    setFormError(null)
    setShowModal(true)
  }

  const handleOpenEdit = (m) => {
    setEditingId(m.id)
    setCreateMode('link')
    setFormData({
      user_id: m.user_id,
      full_name: m.full_name,
      email: m.email,
      password: '',
      status: m.status,
      membership_plan_id: m.membership_plan_id !== null && m.membership_plan_id !== undefined ? m.membership_plan_id : '',
    })
    setFormError(null)
    setShowModal(true)
  }

  const handleUserSelect = (selectedUserId) => {
    const selectedUser = users.find((u) => String(u.id) === String(selectedUserId))
    setFormData({
      ...formData,
      user_id: selectedUserId,
      full_name: selectedUser?.full_name ? selectedUser.full_name : formData.full_name,
      email: selectedUser ? selectedUser.email : formData.email,
    })
  }

  const handleCloseModal = () => {
    setShowModal(false)
    setEditingId(null)
    setFormError(null)
  }

  const handleSave = async (e) => {
    e.preventDefault()
    setSubmitting(true)
    setFormError(null)

    const cleanName = formData.full_name?.trim() || ''
    const cleanEmail = formData.email?.trim() || ''
    const isOneStepCreate = !editingId && createMode === 'create'

    if (isOneStepCreate) {
      if (!cleanName) {
        setFormError('Vui lòng nhập họ và tên của hội viên')
        setSubmitting(false)
        return
      }
      if (!cleanEmail || !cleanEmail.includes('@') || !cleanEmail.includes('.')) {
        setFormError('Vui lòng nhập địa chỉ email hợp lệ (ví dụ: hoivien@gym.com)')
        setSubmitting(false)
        return
      }
      if (!formData.password || formData.password.length < 6) {
        setFormError('Mật khẩu khởi tạo phải có ít nhất 6 ký tự')
        setSubmitting(false)
        return
      }
    } else {
      if (!formData.user_id) {
        setFormError('Vui lòng chọn tài khoản người dùng liên kết với hội viên')
        setSubmitting(false)
        return
      }
      const selectedUser = users.find((u) => u.id === Number(formData.user_id))
      if (selectedUser && selectedUser.role !== 'member' && selectedUser.role !== 'user') {
        setFormError(`Tài khoản ${selectedUser.email} có vai trò là '${selectedUser.role}'. Chỉ tài khoản vai trò 'member' hoặc 'user' mới có thể tạo hồ sơ hội viên.`)
        setSubmitting(false)
        return
      }
      if (!cleanName) {
        setFormError('Vui lòng nhập họ và tên của hội viên')
        setSubmitting(false)
        return
      }
      if (!cleanEmail || !cleanEmail.includes('@') || !cleanEmail.includes('.')) {
        setFormError('Vui lòng nhập địa chỉ email hợp lệ (ví dụ: hoivien@gym.com)')
        setSubmitting(false)
        return
      }
    }

    try {
      const planId = formData.membership_plan_id ? Number(formData.membership_plan_id) : null
      if (isOneStepCreate) {
        await membersApi.createWithAccount({
          email: cleanEmail,
          full_name: cleanName,
          password: formData.password,
          status: formData.status,
          membership_plan_id: planId,
          role: 'member',
        })
        toast.success('Đã tạo tài khoản và hồ sơ hội viên thành công')
      } else {
        const payload = {
          user_id: Number(formData.user_id),
          full_name: cleanName,
          email: cleanEmail,
          status: formData.status,
          membership_plan_id: planId,
        }
        if (editingId) {
          await membersApi.update(editingId, payload)
          toast.success('Cập nhật thông tin hội viên thành công')
        } else {
          await membersApi.create(payload)
          toast.success('Thêm mới hội viên thành công')
        }

        // If a membership plan was assigned, upgrade linked user role to 'member' if currently 'user'
        if (payload.membership_plan_id && payload.user_id) {
          const linkedUser = users.find((u) => Number(u.id) === Number(payload.user_id))
          if (linkedUser && linkedUser.role === 'user') {
            try {
              await usersApi.updateRole(payload.user_id, 'member')
            } catch (roleErr) {
              console.warn('Could not upgrade user role to member:', roleErr)
            }
          }
        }
      }

      handleCloseModal()
      fetchData()
    } catch (err) {
      setFormError(err.message || 'Không thể lưu dữ liệu. Vui lòng thử lại.')
    } finally {
      setSubmitting(false)
    }
  }

  const handleOpenDelete = (id) => {
    setDeleteConfirm({ isOpen: true, id, loading: false })
  }

  const handleConfirmDelete = async () => {
    if (!deleteConfirm.id) return
    setDeleteConfirm((prev) => ({ ...prev, loading: true }))
    try {
      await membersApi.delete(deleteConfirm.id)
      setDeleteConfirm({ isOpen: false, id: null, loading: false })
      toast.success('Đã xóa hội viên thành công')
      fetchData()
    } catch (err) {
      setDeleteConfirm({ isOpen: false, id: null, loading: false })
      const errorMsg = err.message || 'Không thể xóa. Vui lòng thử lại.'
      toast.error(errorMsg)
    }
  }

  const userMap = Object.fromEntries(users.map((u) => [u.id, u]))
  const planMap = Object.fromEntries(plans.map((p) => [p.id, p]))

  const statusOptions = [
    { value: 'all', label: 'Tất cả trạng thái' },
    { value: 'active', label: 'Đang hoạt động' },
    { value: 'inactive', label: 'Tạm ngưng' },
    { value: 'pending', label: 'Chờ kích hoạt' },
    { value: 'expired', label: 'Hết hạn' },
    { value: 'cancelled', label: 'Đã hủy' },
  ]

  const filteredMembers = useMemo(() => {
    return members.filter((m) => {
      const q = searchTerm.trim().toLowerCase()
      const matchSearch =
        !q ||
        (m.full_name && m.full_name.toLowerCase().includes(q)) ||
        (m.email && m.email.toLowerCase().includes(q)) ||
        (m.phone_number && m.phone_number.toLowerCase().includes(q)) ||
        String(m.id).includes(q)
      const matchStatus = statusFilter === 'all' || m.status === statusFilter
      return matchSearch && matchStatus
    })
  }, [members, searchTerm, statusFilter])

  const handleResetFilter = () => {
    setSearchTerm('')
    setStatusFilter('all')
  }

  return (
    <div>
      <ManagementHeader
        title="Hội viên"
        onRefresh={fetchData}
        onAdd={handleOpenAdd}
        addLabel="Thêm hội viên"
      />

      {error && (
        <div className="management-error" role="alert">
          <i className="bi bi-exclamation-circle me-2"></i> {error}
        </div>
      )}

      <ManagementFilterBar
        searchTerm={searchTerm}
        onSearchChange={setSearchTerm}
        searchPlaceholder="Tìm theo tên, email, SĐT hoặc ID..."
        filterValue={statusFilter}
        onFilterChange={setStatusFilter}
        filterOptions={statusOptions}
        filterLabel="Lọc theo trạng thái hội viên"
        totalCount={members.length}
        filteredCount={filteredMembers.length}
        onReset={handleResetFilter}
      />

      <ManagementTable
        minWidth={700}
        columns={[
          { key: 'member', label: 'Hội viên', width: '28%' },
          { key: 'user', label: 'Tài khoản User', width: '24%' },
          { key: 'plan', label: 'Gói tập hiện tại', width: '20%' },
          { key: 'status', label: 'Trạng thái', width: '14%' },
          { key: 'actions', label: 'Hành động', width: '14%', align: 'center' },
        ]}
        loading={loading}
        error={error}
        loadingMessage="Đang tải dữ liệu Hội viên..."
        isEmpty={members.length === 0 || filteredMembers.length === 0}
        emptyMessage={members.length === 0 ? 'Chưa có dữ liệu hội viên nào' : 'Không tìm thấy hội viên nào phù hợp với bộ lọc'}
        emptyIcon={members.length === 0 ? 'bi-inbox' : 'bi-search'}
        emptyAction={
          members.length > 0 && filteredMembers.length === 0 ? (
            <button
              type="button"
              className="management-secondary-button mt-3"
              onClick={handleResetFilter}
            >
              <i className="bi bi-arrow-counterclockwise"></i> Đặt lại bộ lọc
            </button>
          ) : null
        }
      >
        {filteredMembers.map((m) => {
          const linkedUser = m.user || userMap[m.user_id]
          const linkedPlan = m.membership_plan || planMap[m.membership_plan_id]
          return (
            <tr key={m.id}>
              <td className="identity-cell">
                <div className="identity-name">{m.full_name}</div>
                <div className="identity-email">{m.email || 'Chưa có email'}</div>
              </td>
              <td>
                <span className="linked-value"><i className="bi bi-person"></i>{linkedUser ? (linkedUser.full_name ? `${linkedUser.full_name} (${linkedUser.email})` : linkedUser.email) : `Tài khoản #${m.user_id}`}</span>
              </td>
              <td>
                {linkedPlan ? (
                  <span className="primary-cell">{linkedPlan.name}</span>
                ) : (
                  <span className="table-note">Chưa đăng ký</span>
                )}
              </td>
              <td>
                <StatusBadge status={m.status} />
              </td>
              <td className="text-center actions-cell">
                <ActionMenu onEdit={() => handleOpenEdit(m)} onDelete={() => handleOpenDelete(m.id)} />
              </td>
            </tr>
          )
        })}
      </ManagementTable>

      <ManagementModal
        isOpen={showModal}
        onClose={handleCloseModal}
        title={editingId ? `Cập nhật Hội viên #${editingId}` : 'Thêm mới Hội viên'}
        titleId="member-modal-title"
        isSubmitting={submitting}
      >
        <form onSubmit={handleSave}>
          <div className="modal-body">
            {formError && (
              <div className="alert alert-danger py-2 small mb-3">
                <i className="bi bi-exclamation-triangle me-1"></i> {formError}
              </div>
            )}

            {!editingId && (
              <div className="d-flex gap-2 p-1 mb-3" style={{ background: 'var(--page-background)', borderRadius: 'var(--radius-sm)', border: '1px solid var(--border-color)' }}>
                <button
                  type="button"
                  onClick={() => {
                    setCreateMode('create')
                    setFormError(null)
                    setFormData((prev) => ({ ...prev, user_id: '', full_name: '', email: '', password: '' }))
                  }}
                  className={`btn btn-sm flex-fill fw-semibold border-0 ${createMode === 'create' ? 'bg-white text-primary shadow-sm' : 'text-secondary'}`}
                >
                  Tạo tài khoản mới
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setCreateMode('link')
                    setFormError(null)
                    const assignedIds = new Set(members.map((m) => Number(m.user_id)))
                    const firstAvailable = users.find((u) => (u.role === 'member' || u.role === 'user') && !assignedIds.has(Number(u.id)))
                    setFormData((prev) => ({
                      ...prev,
                      user_id: firstAvailable ? firstAvailable.id : '',
                      full_name: firstAvailable?.full_name || '',
                      email: firstAvailable?.email || '',
                      password: '',
                    }))
                  }}
                  className={`btn btn-sm flex-fill fw-semibold border-0 ${createMode === 'link' ? 'bg-white text-primary shadow-sm' : 'text-secondary'}`}
                >
                  Liên kết tài khoản có sẵn
                </button>
              </div>
            )}

            {(editingId || createMode === 'link') && (
              <div className="mb-3">
                <label htmlFor="member-user-id" className="form-label small fw-bold">Chọn Tài khoản User liên kết</label>
                <select
                  id="member-user-id"
                  className="form-select"
                  value={formData.user_id}
                  onChange={(e) => handleUserSelect(e.target.value)}
                  required
                >
                  <option value="">-- Chọn tài khoản User (member / user) --</option>
                  {users.map((u) => {
                    const isEligibleRole = u.role === 'member' || u.role === 'user'
                    const isAssigned = members.some((m) => m.user_id === u.id && m.id !== editingId)
                    const isDisabled = !isEligibleRole || isAssigned
                    let statusNote = ''
                    if (!isEligibleRole) {
                      statusNote = `- [Vai trò ${u.role}: Không thể tạo hồ sơ hội viên]`
                    } else if (isAssigned) {
                      statusNote = '- [Đã có hồ sơ]'
                    }
                    return (
                      <option key={u.id} value={u.id} disabled={isDisabled}>
                        {u.full_name ? `${u.full_name} (${u.email})` : u.email} [{u.role}] {statusNote}
                      </option>
                    )
                  })}
                </select>
              </div>
            )}

            <div className="mb-3">
              <label htmlFor="member-full-name" className="form-label small fw-bold">Họ và Tên Hội viên</label>
              <input
                id="member-full-name"
                type="text"
                className="form-control"
                value={formData.full_name}
                onChange={(e) => setFormData({ ...formData, full_name: e.target.value })}
                required
                placeholder="Ví dụ: Nguyễn Văn An"
              />
            </div>

            <div className="mb-3">
              <label htmlFor="member-email" className="form-label small fw-bold">Email {createMode === 'create' && !editingId ? 'đăng nhập & liên lạc' : 'liên lạc'}</label>
              <input
                id="member-email"
                type="email"
                className="form-control"
                value={formData.email}
                onChange={(e) => setFormData({ ...formData, email: e.target.value })}
                required
              />
            </div>

            {!editingId && createMode === 'create' && (
              <div className="mb-3">
                <label htmlFor="member-password" className="form-label small fw-bold">Mật khẩu khởi tạo</label>
                <input
                  id="member-password"
                  type="password"
                  className="form-control"
                  value={formData.password}
                  onChange={(e) => setFormData({ ...formData, password: e.target.value })}
                  required
                  minLength={6}
                  placeholder="Tối thiểu 6 ký tự"
                />
              </div>
            )}

            <div className="mb-3">
              <label htmlFor="member-plan-id" className="form-label small fw-bold">Chọn Gói tập</label>
              <select
                id="member-plan-id"
                className="form-select"
                value={formData.membership_plan_id}
                onChange={(e) => setFormData({ ...formData, membership_plan_id: e.target.value })}
              >
                <option value="">-- Chưa đăng ký gói tập --</option>
                {plans.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name} - {formatVnd(p.price)} ({p.duration_days} ngày)
                  </option>
                ))}
              </select>
            </div>

            <div className="mb-2">
              <label htmlFor="member-status" className="form-label small fw-bold">Trạng thái Hội viên</label>
              <select
                id="member-status"
                className="form-select"
                value={formData.status}
                onChange={(e) => setFormData({ ...formData, status: e.target.value })}
              >
                <option value="active">Đang hoạt động</option>
                <option value="inactive">Tạm ngưng</option>
                <option value="expired">Hết hạn</option>
              </select>
            </div>
          </div>
          <div className="modal-footer">
            <button type="button" className="management-secondary-button" onClick={handleCloseModal} disabled={submitting}>
              Hủy
            </button>
            <button type="submit" className="management-primary-button" disabled={submitting}>
              {submitting ? 'Đang lưu...' : (editingId ? 'Lưu thay đổi' : 'Thêm mới')}
            </button>
          </div>
        </form>
      </ManagementModal>

      <ConfirmDialog
        isOpen={deleteConfirm.isOpen}
        title="Xóa hồ sơ hội viên"
        message={`Bạn có chắc muốn xóa hội viên #${deleteConfirm.id}? Dữ liệu liên quan có thể ngăn thao tác này.`}
        confirmText="Xóa hội viên"
        cancelText="Giữ lại"
        variant="danger"
        loading={deleteConfirm.loading}
        onConfirm={handleConfirmDelete}
        onCancel={() => setDeleteConfirm({ isOpen: false, id: null, loading: false })}
      />
    </div>
  )
}
