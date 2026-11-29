import { useState, useEffect, useCallback } from 'react'
import { invoicesApi, vnpayApi } from '../../services/api'
import LoadingSpinner from '../../components/LoadingSpinner'
import StatusBadge from '../../components/StatusBadge'
import { formatVnd, formatDateTime } from '../../components/managementUtils'

export default function MemberHistoryPage({ currentMember }) {
  const memberId = currentMember?.id
  const [invoices, setInvoices] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [paying, setPaying] = useState(false)

  const fetchInvoices = useCallback(async () => {
    if (!memberId) return
    setLoading(true)
    setError(null)
    try {
      const res = await invoicesApi.getAll()
      setInvoices((res.data || []).sort((a, b) => b.id - a.id))
    } catch {
      setError('Lỗi khi tải lịch sử giao dịch')
    } finally {
      setLoading(false)
    }
  }, [memberId])

  useEffect(() => {
    fetchInvoices()
  }, [fetchInvoices])

  const payInvoice = async (id) => {
    setPaying(true)
    setError(null)
    try {
      const { data } = await vnpayApi.createPaymentUrl(id)
      window.location.assign(data.payment_url)
    } catch (err) {
      setError(err.response?.data?.detail || 'Không mở được trang thanh toán VNPay')
      setPaying(false)
    }
  }

  const totalSpent = invoices
    .filter((inv) => inv.status === 'paid')
    .reduce((sum, inv) => sum + (Number(inv.amount_paid) || Number(inv.amount) || 0), 0)

  return (
    <div className="member-history-page">
      <div className="management-header">
        <div>
          <h1>Lịch sử giao dịch</h1>
          <p>Xem danh sách các hóa đơn, khoản phí đăng ký gói tập và thanh toán cá nhân</p>
        </div>
        <button className="management-secondary-button" type="button" onClick={fetchInvoices}>
          <i className="bi bi-arrow-clockwise"></i> Làm mới
        </button>
      </div>

      {error && (
        <div className="management-error" role="alert">
          <i className="bi bi-exclamation-circle me-2"></i> {error}
        </div>
      )}

      {/* Summary Highlights */}
      <div className="kpi-grid" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))' }}>
        <div className="kpi-card">
          <div className="kpi-card-top">
            <span className="kpi-icon"><i className="bi bi-wallet2"></i></span>
          </div>
          <div>
            <div className="kpi-card-value" style={{ color: 'var(--color-primary)' }}>
              {formatVnd(totalSpent)}
            </div>
            <div className="kpi-card-label">Tổng chi tiêu thành công</div>
          </div>
        </div>
        <div className="kpi-card">
          <div className="kpi-card-top">
            <span className="kpi-icon"><i className="bi bi-receipt"></i></span>
          </div>
          <div>
            <div className="kpi-card-value">
              {invoices.length} hóa đơn
            </div>
            <div className="kpi-card-label">Tổng số giao dịch</div>
          </div>
        </div>
      </div>

      {memberId && loading ? (
        <LoadingSpinner message="Đang tải lịch sử giao dịch..." />
      ) : invoices.length === 0 ? (
        <div className="management-empty">
          <i className="bi bi-receipt-cutoff"></i>
          <p>Bạn chưa có giao dịch hóa đơn nào</p>
        </div>
      ) : (
        <div className="management-table-shell">
          <div className="management-table-scroll">
            <table className="management-table">
              <thead>
                <tr>
                  <th style={{ width: '15%' }}>Mã hóa đơn</th>
                  <th style={{ width: '30%' }}>Khoản mục</th>
                  <th style={{ width: '18%' }}>Số tiền</th>
                  <th style={{ width: '18%' }}>Đã thanh toán</th>
                  <th style={{ width: '19%' }}>Trạng thái</th>
                </tr>
              </thead>
              <tbody>
                {invoices.map((inv) => (
                  <tr key={inv.id}>
                    <td>
                      <span className="technical-id">#HĐ-{inv.id}</span>
                    </td>
                    <td>
                      <div className="primary-cell">Phí dịch vụ phòng gym</div>
                      <div className="secondary-cell">
                        {inv.created_at ? formatDateTime(inv.created_at) : 'Ghi nhận từ hệ thống'}
                      </div>
                    </td>
                    <td>
                      <span className="money">{formatVnd(inv.amount)}</span>
                    </td>
                    <td>
                      <span className="money is-success">{formatVnd(inv.amount_paid || (inv.status === 'paid' ? inv.amount : 0))}</span>
                    </td>
                    <td>
                      <StatusBadge status={inv.status} />
                      {['pending', 'partially_paid'].includes(inv.status) && (
                        <button
                          className="management-secondary-button mt-2"
                          type="button"
                          disabled={paying}
                          onClick={() => payInvoice(inv.id)}
                        >
                          Thanh toán VNPay
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  )
}
