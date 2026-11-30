import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  API_DOCS_URL,
  getAlerts,
  getDevices,
  getHealth,
  registerDevice,
  updateDeviceStatus,
} from './api/client'
import type { Alert, Device, DeviceCreate, DeviceStatus, DeviceType } from './api/types'
import './App.css'

type Page = 'overview' | 'devices' | 'alerts'
type ConnectionState = 'checking' | 'connected' | 'disconnected'

const navigation: { id: Page; label: string; icon: string }[] = [
  { id: 'overview', label: 'Overview', icon: '◫' },
  { id: 'devices', label: 'Devices', icon: '▦' },
  { id: 'alerts', label: 'Alerts', icon: '◉' },
]

function formatDate(value: string): string {
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: 'medium',
    timeStyle: 'short',
  }).format(new Date(value))
}

async function loadDashboardData(): Promise<{
  devices: Device[]
  alerts: Alert[]
  connection: ConnectionState
}> {
  const [devices, alerts, health] = await Promise.all([
    getDevices(),
    getAlerts(),
    getHealth(),
  ])
  const connection: ConnectionState =
    health.status === 'ok' ? 'connected' : 'disconnected'
  return { devices, alerts, connection }
}

function App() {
  const [page, setPage] = useState<Page>('overview')
  const [devices, setDevices] = useState<Device[]>([])
  const [alerts, setAlerts] = useState<Alert[]>([])
  const [connection, setConnection] = useState<ConnectionState>('checking')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [showForm, setShowForm] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [search, setSearch] = useState('')
  const [filter, setFilter] = useState<'all' | DeviceStatus>('all')

  const refresh = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const data = await loadDashboardData()
      setDevices(data.devices)
      setAlerts(data.alerts)
      setConnection(data.connection)
    } catch (loadError) {
      setConnection('disconnected')
      setError(
        loadError instanceof Error
          ? loadError.message
          : 'Unable to load NetPulse data.',
      )
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    let active = true
    loadDashboardData()
      .then((data) => {
        if (active) {
          setDevices(data.devices)
          setAlerts(data.alerts)
          setConnection(data.connection)
        }
      })
      .catch((loadError: unknown) => {
        if (active) {
          setConnection('disconnected')
          setError(
            loadError instanceof Error
              ? loadError.message
              : 'Unable to load NetPulse data.',
          )
        }
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [])

  const onlineCount = devices.filter((device) => device.status === 'online').length
  const offlineCount = devices.length - onlineCount
  const visibleDevices = useMemo(() => {
    const query = search.trim().toLowerCase()
    return devices.filter((device) => {
      const matchesFilter = filter === 'all' || device.status === filter
      const matchesSearch =
        !query ||
        [device.name, device.device_id, device.device_type, device.ip_address]
          .join(' ')
          .toLowerCase()
          .includes(query)
      return matchesFilter && matchesSearch
    })
  }, [devices, filter, search])

  async function handleRegister(device: DeviceCreate) {
    setSubmitting(true)
    setError('')
    try {
      await registerDevice(device)
      setShowForm(false)
      await refresh()
    } catch (submitError) {
      setError(
        submitError instanceof Error
          ? submitError.message
          : 'Unable to register this device.',
      )
    } finally {
      setSubmitting(false)
    }
  }

  async function handleStatusChange(device: Device, status: DeviceStatus) {
    setError('')
    try {
      await updateDeviceStatus(device.device_id, status)
      await refresh()
    } catch (updateError) {
      setError(
        updateError instanceof Error
          ? updateError.message
          : 'Unable to update device status.',
      )
    }
  }

  const pageTitle =
    page === 'overview' ? 'Network overview' : page === 'devices' ? 'Devices' : 'Alerts'

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <a
          className="brand"
          href="#overview"
          onClick={(event) => {
            event.preventDefault()
            setPage('overview')
          }}
        >
          <span className="brand-mark" aria-hidden="true">
            <span />
            <span />
            <span />
            <span />
          </span>
          <span>
            <strong>netpulse</strong>
            <small>NETWORK OPERATIONS</small>
          </span>
        </a>

        <div className="sidebar-label">WORKSPACE</div>
        <nav className="navigation" aria-label="Main navigation">
          {navigation.map((item) => (
            <button
              className={`nav-item ${page === item.id ? 'active' : ''}`}
              key={item.id}
              onClick={() => setPage(item.id)}
              type="button"
            >
              <span className="nav-icon" aria-hidden="true">
                {item.icon}
              </span>
              {item.label}
              {item.id === 'alerts' && alerts.length > 0 && (
                <span className="nav-count">{alerts.length}</span>
              )}
            </button>
          ))}
        </nav>

        <div className="sidebar-bottom">
          <div className="sidebar-label">SYSTEM</div>
          <a className="sidebar-link" href={API_DOCS_URL} target="_blank" rel="noreferrer">
            <span aria-hidden="true">↗</span>
            API documentation
          </a>
          <div className="profile">
            <div className="avatar">NP</div>
            <div>
              <strong>NetPulse Admin</strong>
              <small>Network operator</small>
            </div>
            <span className="profile-menu" aria-hidden="true">···</span>
          </div>
        </div>
      </aside>

      <main className="main-content">
        <header className="topbar">
          <div className="breadcrumbs">
            <span>Workspace</span>
            <span className="crumb-separator">/</span>
            <strong>{pageTitle}</strong>
          </div>
          <div className="topbar-actions">
            <span className={`connection ${connection}`}>
              <span className="connection-dot" />
              {connection === 'checking'
                ? 'Connecting'
                : connection === 'connected'
                  ? 'API connected'
                  : 'API unavailable'}
            </span>
            <button
              className="icon-button"
              onClick={() => void refresh()}
              type="button"
              aria-label="Refresh data"
              title="Refresh data"
              disabled={loading}
            >
              ↻
            </button>
          </div>
        </header>

        <div className="page-content">
          <section className="page-heading">
            <div>
              <div className="eyebrow">MONITORING CENTER <span>·</span> LIVE</div>
              <h1>{pageTitle}</h1>
              <p>
                {page === 'overview'
                  ? 'Monitor device health and network activity in one place.'
                  : page === 'devices'
                    ? 'Manage, monitor, and update your network devices.'
                    : 'Review offline transitions detected across your network.'}
              </p>
            </div>
            <div className="heading-actions">
              <span className="updated-label">
                {loading ? 'Updating…' : 'Live data'}
              </span>
              <button
                className="button button-primary"
                onClick={() => {
                  setError('')
                  setShowForm(true)
                  setPage('devices')
                }}
                type="button"
              >
                <span aria-hidden="true">＋</span> Add device
              </button>
            </div>
          </section>

          {error && (
            <div className="error-banner" role="alert">
              <span>{error}</span>
              <button type="button" onClick={() => void refresh()}>
                Try again
              </button>
              <button className="dismiss-error" type="button" onClick={() => setError('')} aria-label="Dismiss error">
                ×
              </button>
            </div>
          )}

          {page !== 'alerts' && (
            <section className="stat-grid" aria-label="Device summary">
              <StatCard
                label="Total devices"
                value={devices.length}
                note="Registered in network"
                icon="▦"
                tone="violet"
              />
              <StatCard
                label="Online"
                value={onlineCount}
                note={devices.length ? `${Math.round((onlineCount / devices.length) * 100)}% of devices` : 'No devices yet'}
                icon="↗"
                tone="green"
              />
              <StatCard
                label="Offline"
                value={offlineCount}
                note={offlineCount ? 'Needs attention' : 'All systems operational'}
                icon="⌁"
                tone={offlineCount ? 'amber' : 'blue'}
              />
              <StatCard
                label="Active alerts"
                value={alerts.length}
                note="Offline transition events"
                icon="◉"
                tone="rose"
              />
            </section>
          )}

          {page === 'overview' && (
            <section className="content-card">
              <div className="card-heading">
                <div>
                  <h2>Device health</h2>
                  <p>A live view of registered infrastructure</p>
                </div>
                <button className="text-button" onClick={() => setPage('devices')} type="button">
                  View all devices <span aria-hidden="true">→</span>
                </button>
              </div>
              <DeviceTable
                devices={devices.slice(0, 5)}
                loading={loading}
                onStatusChange={handleStatusChange}
              />
              <div className="overview-lower">
                <div className="subsection-title">
                  <div>
                    <h2>Recent alerts</h2>
                    <p>Latest network events</p>
                  </div>
                  <button className="text-button" onClick={() => setPage('alerts')} type="button">
                    View all <span aria-hidden="true">→</span>
                  </button>
                </div>
                <AlertsList alerts={alerts.slice(0, 4)} loading={loading} />
              </div>
            </section>
          )}

          {page === 'devices' && (
            <>
              {showForm && (
                <DeviceForm
                  submitting={submitting}
                  onCancel={() => setShowForm(false)}
                  onSubmit={handleRegister}
                />
              )}
              <section className="content-card">
                <div className="card-heading device-toolbar">
                  <div>
                    <h2>All devices <span className="subtle-count">{devices.length}</span></h2>
                    <p>Search your network inventory and update status</p>
                  </div>
                  <div className="table-controls">
                    <label className="search-box">
                      <span aria-hidden="true">⌕</span>
                      <input
                        aria-label="Search devices"
                        onChange={(event) => setSearch(event.target.value)}
                        placeholder="Search devices"
                        value={search}
                      />
                    </label>
                    <select
                      aria-label="Filter device status"
                      className="filter-select"
                      onChange={(event) => setFilter(event.target.value as 'all' | DeviceStatus)}
                      value={filter}
                    >
                      <option value="all">All status</option>
                      <option value="online">Online</option>
                      <option value="offline">Offline</option>
                    </select>
                  </div>
                </div>
                <DeviceTable
                  devices={visibleDevices}
                  loading={loading}
                  onStatusChange={handleStatusChange}
                />
              </section>
            </>
          )}

          {page === 'alerts' && (
            <section className="content-card">
              <div className="card-heading">
                <div>
                  <h2>Alert history <span className="subtle-count">{alerts.length}</span></h2>
                  <p>Alerts are created when a device transitions from online to offline.</p>
                </div>
              </div>
                <AlertsList alerts={alerts} loading={loading} />
            </section>
          )}

          <footer className="page-footer">
            <span>NetPulse Network Monitoring</span>
            <span>API status: {connection === 'connected' ? 'Healthy' : connection === 'checking' ? 'Checking' : 'Disconnected'}</span>
          </footer>
        </div>
      </main>
    </div>
  )
}

function StatCard({
  label,
  value,
  note,
  icon,
  tone,
}: {
  label: string
  value: number
  note: string
  icon: string
  tone: string
}) {
  return (
    <article className="stat-card">
      <div className="stat-top">
        <span>{label}</span>
        <span className={`stat-icon ${tone}`} aria-hidden="true">{icon}</span>
      </div>
      <strong className="stat-value">{value.toLocaleString()}</strong>
      <span className="stat-note">{note}</span>
    </article>
  )
}

function DeviceTable({
  devices,
  loading,
  onStatusChange,
}: {
  devices: Device[]
  loading: boolean
  onStatusChange: (device: Device, status: DeviceStatus) => void
}) {
  if (loading && devices.length === 0) {
    return <div className="table-message">Loading device inventory…</div>
  }
  if (!loading && devices.length === 0) {
    return (
      <div className="empty-state">
        <span className="empty-icon">▦</span>
        <strong>No devices found</strong>
        <p>Register a device to start monitoring your network.</p>
      </div>
    )
  }

  return (
    <div className="table-scroll">
      <table className="device-table">
        <thead>
          <tr>
            <th>DEVICE</th>
            <th>TYPE</th>
            <th>IP ADDRESS</th>
            <th>LOCATION</th>
            <th>STATUS</th>
            <th aria-label="Actions" />
          </tr>
        </thead>
        <tbody>
          {devices.map((device) => (
            <tr key={device.device_id}>
              <td>
                <div className="device-name">
                  <span className={`device-avatar ${device.device_type}`}>
                    {device.device_type === 'router' ? '⌁' : device.device_type === 'switch' ? '⇄' : '▣'}
                  </span>
                  <span>
                    <strong>{device.name}</strong>
                    <small>{device.device_id}</small>
                  </span>
                </div>
              </td>
              <td className="capitalize">{device.device_type}</td>
              <td className="mono">{device.ip_address}</td>
              <td>{device.location || <span className="muted">—</span>}</td>
              <td>
                <span className={`status-pill ${device.status}`}>
                  <span /> {device.status}
                </span>
              </td>
              <td>
                <select
                  aria-label={`Update ${device.name} status`}
                  className="row-status-select"
                  onChange={(event) =>
                    onStatusChange(device, event.target.value as DeviceStatus)
                  }
                  value={device.status}
                >
                  <option value="online">Set online</option>
                  <option value="offline">Set offline</option>
                </select>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function DeviceForm({
  submitting,
  onCancel,
  onSubmit,
}: {
  submitting: boolean
  onCancel: () => void
  onSubmit: (device: DeviceCreate) => void
}) {
  const [deviceId, setDeviceId] = useState('')
  const [name, setName] = useState('')
  const [deviceType, setDeviceType] = useState<DeviceType>('router')
  const [ipAddress, setIpAddress] = useState('')
  const [location, setLocation] = useState('')
  const [status, setStatus] = useState<DeviceStatus>('online')

  function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    onSubmit({
      device_id: deviceId.trim(),
      name: name.trim(),
      device_type: deviceType,
      ip_address: ipAddress.trim(),
      status,
      location: location.trim() || null,
    })
  }

  return (
    <section className="content-card form-card">
      <div className="card-heading">
        <div>
          <h2>Register a device</h2>
          <p>Enter the device details to add it to your network.</p>
        </div>
        <button className="close-button" onClick={onCancel} type="button" aria-label="Close form">
          ×
        </button>
      </div>
      <form className="device-form" onSubmit={submit}>
        <label>
          Device ID
          <input
            autoComplete="off"
            maxLength={100}
            onChange={(event) => setDeviceId(event.target.value)}
            placeholder="RTR-101"
            required
            value={deviceId}
          />
        </label>
        <label>
          Device name
          <input
            maxLength={255}
            onChange={(event) => setName(event.target.value)}
            placeholder="Branch Router"
            required
            value={name}
          />
        </label>
        <label>
          Device type
          <select
            onChange={(event) => setDeviceType(event.target.value as DeviceType)}
            value={deviceType}
          >
            <option value="router">Router</option>
            <option value="switch">Switch</option>
            <option value="server">Server</option>
          </select>
        </label>
        <label>
          IPv4 address
          <input
            inputMode="decimal"
            onChange={(event) => setIpAddress(event.target.value)}
            pattern="^(?:(?:25[0-5]|2[0-4][0-9]|1?[0-9]?[0-9])\.){3}(?:25[0-5]|2[0-4][0-9]|1?[0-9]?[0-9])$"
            placeholder="192.168.10.1"
            required
            title="Enter a valid IPv4 address."
            value={ipAddress}
          />
        </label>
        <label>
          Location <span className="optional-label">Optional</span>
          <input
            maxLength={255}
            onChange={(event) => setLocation(event.target.value)}
            placeholder="Branch office"
            value={location}
          />
        </label>
        <label>
          Initial status
          <select onChange={(event) => setStatus(event.target.value as DeviceStatus)} value={status}>
            <option value="online">Online</option>
            <option value="offline">Offline</option>
          </select>
        </label>
        <div className="form-actions">
          <button className="button button-secondary" onClick={onCancel} type="button">
            Cancel
          </button>
          <button className="button button-primary" disabled={submitting} type="submit">
            {submitting ? 'Saving…' : 'Register device'}
          </button>
        </div>
      </form>
    </section>
  )
}

function AlertsList({
  alerts,
  loading,
}: {
  alerts: Alert[]
  loading: boolean
}) {
  if (loading && alerts.length === 0) {
    return <div className="table-message">Loading alerts…</div>
  }
  if (alerts.length === 0) {
    return (
      <div className="empty-state compact">
        <span className="empty-icon">✓</span>
        <strong>No alerts</strong>
        <p>Offline transitions will appear here.</p>
      </div>
    )
  }
  return (
    <div className="alerts-list">
      {alerts.map((alert, index) => (
        <article className="alert-row" key={`${alert.device_id}-${alert.timestamp}-${index}`}>
          <div className="alert-indicator">!</div>
          <div className="alert-copy">
            <strong>{alert.message}</strong>
            <span>Device ID: <code>{alert.device_id}</code></span>
          </div>
          <span className="alert-time">{formatDate(alert.timestamp)}</span>
        </article>
      ))}
    </div>
  )
}

export default App
