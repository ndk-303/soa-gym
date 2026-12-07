import { useState, useEffect } from 'react'
import { usersApi, membersApi, plansApi, classesApi, bookingsApi, invoicesApi, attendanceApi } from '../services/api'
import StatusBadge from '../components/StatusBadge'
import { formatVnd } from '../components/managementUtils'

export default function Dashboard({ onTabChange }) {
  const [stats, setStats] = useState({
    usersCount: 0,
    membersCount: 0,
    plansCount: 0,
    classesCount: 0,
    bookingsCount: 0,
    invoicesCount: 0,
    attendanceCount: 0,
    totalRevenue: 0,
    recentInvoices: [],
    recentMembers: [],
    loading: true,
    error: null,
  })

  useEffect(() => {
    loadOverview()
  }, [])

  async function loadOverview() {
    setStats((prev) => ({ ...prev, loading: true, error: null }))
    try {
      const [users, members, plans, classes, bookings, invoices, attendance] = await Promise.allSettled([
        usersApi.getAll(),
        membersApi.getAll(),
        plansApi.getAll(),
        classesApi.getAll(),
        bookingsApi.getAll(),
        invoicesApi.getAll(),
        attendanceApi.getAll(),
      ])

      const results = [users, members, plans, classes, bookings, invoices, attendance]
      const names = ['tài khoản', 'hội viên', 'gói tập', 'lớp học', 'đặt chỗ', 'hóa đơn', 'điểm danh']
      const failedResources = results.flatMap((result, index) =>
        result.status === 'rejected' || !Array.isArray(result.value?.data) ? [names[index]] : [],
      )
      const data = (result) => result.status === 'fulfilled' && Array.isArray(result.value?.data) ? result.value.data : null
      const invoicesData = data(invoices)
      const membersData = data(members)

      // Calculate paid revenue
      const totalRevenue = invoicesData?.filter((inv) => inv.status === 'paid')
        .reduce((sum, inv) => sum + (Number(inv.amount_paid) || Number(inv.amount) || 0), 0) ?? null

      setStats({
        usersCount: data(users)?.length ?? null,
        membersCount: membersData?.length ?? null,
        plansCount: data(plans)?.length ?? null,
        classesCount: data(classes)?.length ?? null,
        bookingsCount: data(bookings)?.length ?? null,
        invoicesCount: invoicesData?.length ?? null,
        attendanceCount: data(attendance)?.length ?? null,
        totalRevenue,
        recentInvoices: invoicesData?.slice(-5).reverse() ?? null,
        recentMembers: membersData?.slice(-5).reverse() ?? null,
        loading: false,
        error: failedResources.length ? `Không thể tải dữ liệu: ${failedResources.join(', ')}` : null,
      })
    } catch {
      setStats((prev) => ({ ...prev, loading: false, error: 'Không thể tải dữ liệu tổng quan', recentInvoices: null, recentMembers: null, membersCount: null, totalRevenue: null, classesCount: null, attendanceCount: null }))
    }
  }

  const statCards = [
    {
      title: 'Hội viên đăng ký',
      count: stats.membersCount,
      sub: `${stats.usersCount} tài khoản người dùng`,
      icon: 'bi-people',
      tab: 'members',
      group: 'Hội viên',
    },
    {
      title: 'Doanh thu thu về',
      isCurrency: true,
      count: stats.totalRevenue,
      sub: `${stats.invoicesCount} hóa đơn phát hành`,
      icon: 'bi-cash-stack',
      tab: 'invoices',
      group: 'Tài chính',
    },
    {
      title: 'Lớp học & Ca tập',
      count: stats.classesCount,
      sub: `${stats.plansCount} gói tập khả dụng`,
      icon: 'bi-calendar-event',
      tab: 'classes',
      group: 'Vận hành',
    },
    {
      title: 'Lượt điểm danh',
      count: stats.attendanceCount,
      sub: `${stats.bookingsCount} lượt đặt trước`,
      icon: 'bi-qr-code-scan',
      tab: 'attendance',
      group: 'Vận hành',
    },
  ]

  const formatNumber = (value) => new Intl.NumberFormat('vi-VN').format(value)

  return (
    <div className="dashboard-page">
      <div className="dashboard-header">
        <h1>Tổng quan hệ thống</h1>
        <button className="refresh-button" type="button" onClick={loadOverview} disabled={stats.loading}>
          <i className={`bi ${stats.loading ? 'bi-arrow-repeat spin' : 'bi-arrow-clockwise'}`}></i>
          Làm mới
        </button>
      </div>

      {stats.error && (
        <div className="dashboard-alert" role="alert">
          <i className="bi bi-exclamation-triangle"></i>
          <div>{stats.error}. Vui lòng chọn Làm mới để thử lại.</div>
        </div>
      )}

      {/* KPI Metric Grid */}
      <div className="kpi-grid">
        {statCards.map((c) => (
          <button
            type="button"
            key={c.tab}
            className="kpi-card"
            onClick={() => onTabChange(c.tab)}
          >
            <div className="kpi-card-top">
              <span className="kpi-icon"><i className={`bi ${c.icon}`}></i></span>
            </div>
            <div>
              <div className="kpi-card-value">
                {stats.loading ? (
                  <span className="kpi-skeleton"></span>
                ) : c.count == null ? (
                  <span>Không có dữ liệu</span>
                ) : c.isCurrency ? (
                  formatVnd(c.count)
                ) : (
                  formatNumber(c.count)
                )}
              </div>
              <div className="kpi-card-label">{c.title}</div>
            </div>
          </button>
        ))}
      </div>

      {/* Live Operational Feeds */}
      <div className="dashboard-split-grid">
        {/* Recent Invoices Panel */}
        <div className="dashboard-panel">
          <div className="dashboard-panel-header">
            <h2 className="dashboard-panel-title">
              <i className="bi bi-receipt"></i> Hóa đơn gần đây
            </h2>
            <button
              type="button"
              className="dashboard-panel-action"
              onClick={() => onTabChange('invoices')}
            >
              Xem tất cả <i className="bi bi-chevron-right ms-1"></i>
            </button>
          </div>
          <div className="dashboard-panel-body">
            {stats.loading ? (
              <div className="dashboard-empty-panel">Đang tải danh sách hóa đơn...</div>
            ) : stats.recentInvoices === null ? (
              <div className="dashboard-empty-panel">Không thể tải hóa đơn. Vui lòng làm mới để thử lại.</div>
            ) : stats.recentInvoices.length === 0 ? (
              <div className="dashboard-empty-panel">Chưa có giao dịch hóa đơn nào</div>
            ) : (
              <table className="dashboard-table-compact">
                <tbody>
                  {stats.recentInvoices.map((inv) => (
                    <tr key={inv.id}>
                      <td>
                        <div className="fw-semibold text-dark">Hóa đơn #{inv.id}</div>
                        <div className="text-muted small">Hội viên #{inv.member_id}</div>
                      </td>
                      <td className="text-end">
                        <div className="fw-bold text-dark">{formatVnd(inv.amount)}</div>
                      </td>
                      <td className="text-end" style={{ width: '130px' }}>
                        <StatusBadge status={inv.status} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </div>

        {/* Recent Members Panel */}
        <div className="dashboard-panel">
          <div className="dashboard-panel-header">
            <h2 className="dashboard-panel-title">
              <i className="bi bi-people"></i> Hội viên mới nhất
            </h2>
            <button
              type="button"
              className="dashboard-panel-action"
              onClick={() => onTabChange('members')}
            >
              Xem tất cả <i className="bi bi-chevron-right ms-1"></i>
            </button>
          </div>
          <div className="dashboard-panel-body">
            {stats.loading ? (
              <div className="dashboard-empty-panel">Đang tải danh sách hội viên...</div>
            ) : stats.recentMembers === null ? (
              <div className="dashboard-empty-panel">Không thể tải hội viên. Vui lòng làm mới để thử lại.</div>
            ) : stats.recentMembers.length === 0 ? (
              <div className="dashboard-empty-panel">Chưa có hồ sơ hội viên nào</div>
            ) : (
              <table className="dashboard-table-compact">
                <tbody>
                  {stats.recentMembers.map((m) => (
                    <tr key={m.id}>
                      <td>
                        <div className="fw-semibold text-dark">{m.full_name}</div>
                        <div className="text-muted small">{m.email || 'Chưa có email'}</div>
                      </td>
                      <td className="text-end" style={{ width: '130px' }}>
                        <StatusBadge status={m.status} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}
