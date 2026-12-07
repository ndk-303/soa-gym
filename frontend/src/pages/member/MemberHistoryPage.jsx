import { useState, useEffect, useCallback } from 'react'
import { invoicesApi, vnpayApi } from '../../services/api'
import LoadingSpinner from '../../components/LoadingSpinner'
import StatusBadge from '../../components/StatusBadge'
import { formatVnd, formatDateTime } from '../../components/managementUtils'
import { useToast } from '../../context/ToastContext'

export default function MemberHistoryPage({ currentMember, onMemberRefresh }) {
  const toast = useToast()
  const [invoices, setInvoices] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [payingInvoiceId, setPayingInvoiceId] = useState(null)
  const [activatingInvoiceId, setActivatingInvoiceId] = useState(null)

  const handlePayWithVnpay = async (inv) => {
    const remaining = Math.max(0, Number(inv.amount || 0) - Number(inv.amount_paid || 0))
    if (remaining <= 0) return
    setPayingInvoiceId(inv.id)
    try {
      const res = inv.plan_id != null
        ? await vnpayApi.createPaymentUrl(inv.id)
        : await vnpayApi.createPaymentUrl(inv.id, remaining)
      if (res.data?.payment_recorded) {
        if (res.data.membership_activated) {
          toast.success('Đã xác nhận thanh toán và kích hoạt gói tập.')
        } else {
          toast.error('Đã thanh toán nhưng gói tập chưa được kích hoạt. Hãy thử kích hoạt lại; không thanh toán lại.')
        }
        await Promise.all([fetchInvoices(), onMemberRefresh?.()])
        setPayingInvoiceId(null)
        return
      }
      if (!res.data?.payment_url) throw new Error('Không nhận được liên kết thanh toán.')
      window.location.assign(res.data.payment_url)
    } catch (err) {
      const detail = err.response?.data?.detail
      toast.error(typeof detail === 'string' && /[à-ỹ]/i.test(detail)
        ? detail
        : 'Chưa thể kiểm tra hoặc khởi tạo thanh toán VNPay. Nếu đã thanh toán, đừng thanh toán lại; vui lòng thử kiểm tra sau.')
      setPayingInvoiceId(null)
    }
  }

  const fetchInvoices = useCallback(async () => {
    if (!currentMember?.id) {
      setInvoices([])
      setError(null)
      setLoading(false)
      return
    }
    setLoading(true)
    setError(null)
    try {
      const res = await invoicesApi.getAll()
      const allInvoices = res.data || []
      // Filter invoices strictly for current member
      const memberInvoices = allInvoices.filter(
        (inv) => String(inv.member_id) === String(currentMember.id)
      )
      // Sort most recent first
      setInvoices(memberInvoices.sort((a, b) => b.id - a.id))
    } catch {
      setError('Không thể tải lịch sử giao dịch. Vui lòng thử lại.')
    } finally {
      setLoading(false)
    }
  }, [currentMember?.id])

  const handleActivateMembership = async (inv) => {
    setActivatingInvoiceId(inv.id)
    try {
      await vnpayApi.activateMembership(inv.id)
      toast.success('Gói tập đã được kích hoạt thành công.')
      await Promise.all([fetchInvoices(), onMemberRefresh?.()])
    } catch {
      toast.error('Chưa thể kích hoạt gói tập. Bạn đã thanh toán, vui lòng thử kích hoạt lại sau; không thanh toán lại.')
    } finally {
      setActivatingInvoiceId(null)
    }
  }

  useEffect(() => {
    fetchInvoices()
  }, [fetchInvoices])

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

      {!error && !loading && currentMember?.id && <div className="kpi-grid" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))' }}>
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
      </div>}

      {loading ? (
        <LoadingSpinner message="Đang tải lịch sử giao dịch..." />
      ) : error || !currentMember?.id ? null : invoices.length === 0 ? (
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
                  <th style={{ width: '13%' }}>Mã hóa đơn</th>
                  <th style={{ width: '25%' }}>Khoản mục</th>
                  <th style={{ width: '16%' }}>Số tiền</th>
                  <th style={{ width: '16%' }}>Đã thanh toán</th>
                  <th style={{ width: '15%' }}>Trạng thái</th>
                  <th style={{ width: '15%', textAlign: 'center' }}>Hành động</th>
                </tr>
              </thead>
              <tbody>
                {invoices.map((inv) => {
                  const remaining = Math.max(0, Number(inv.amount || 0) - Number(inv.amount_paid || 0))
                  const canPayOnline = inv.status !== 'paid' && inv.status !== 'cancelled' && remaining > 0
                  const activationPending = inv.plan_id != null && inv.status === 'paid' && inv.membership_activated === false
                  return (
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
                        {activationPending && <div className="secondary-cell">Đã thanh toán, chưa kích hoạt. Thử kích hoạt lại; không thanh toán lại.</div>}
                        {inv.plan_id != null && inv.status === 'pending' && !inv.vnpay_attempt_failed &&
                          <div className="secondary-cell">Chờ xác nhận VNPay. Nếu đã thanh toán, hãy kiểm tra trước khi thử lại.</div>}
                      </td>
                      <td style={{ textAlign: 'center' }}>
                        {activationPending ? (
                          <button
                            type="button"
                            className="management-primary-button"
                            style={{ padding: '4px 10px', minHeight: '30px', fontSize: '12.5px' }}
                            onClick={() => handleActivateMembership(inv)}
                            disabled={activatingInvoiceId !== null}
                          >
                            {activatingInvoiceId === inv.id ? 'Đang kích hoạt...' : 'Thử kích hoạt lại'}
                          </button>
                        ) : canPayOnline ? (
                          <button
                            type="button"
                            className="management-primary-button"
                            style={{ padding: '4px 10px', minHeight: '30px', fontSize: '12.5px' }}
                            onClick={() => handlePayWithVnpay(inv)}
                            disabled={payingInvoiceId === inv.id}
                          >
                            <i className="bi bi-credit-card"></i>
                            {payingInvoiceId === inv.id ? 'Đang kiểm tra...' : inv.plan_id != null && !inv.vnpay_attempt_failed ? 'Kiểm tra VNPay' : 'VNPay'}
                          </button>
                        ) : (
                          <span className="text-muted small">—</span>
                        )}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  )
}
