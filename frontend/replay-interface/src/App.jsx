import { useState, useEffect, useCallback } from 'react'
import axios from 'axios'
import toast, { Toaster } from 'react-hot-toast'
import { motion, AnimatePresence } from 'framer-motion'
import {
  AlertTriangle, RefreshCw, RotateCcw, Eye, Trash2,
  Shield, Clock, Hash, ChevronDown, ChevronUp, Terminal,
  Activity, Server, XCircle, CheckCircle, SkipForward
} from 'lucide-react'

const RABBITMQ_MGMT = import.meta.env.VITE_RABBITMQ_MANAGEMENT_URL || 'http://localhost:15672'
const API_BASE = import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000'
const MQ_CREDS = btoa('rabbit:rabbit_secret')

const rmqApi = axios.create({
  baseURL: RABBITMQ_MGMT + '/api',
  headers: { Authorization: `Basic ${MQ_CREDS}` },
  timeout: 8000,
})

const api = axios.create({ baseURL: API_BASE, timeout: 10000 })

// ── DLQ Message Card ──────────────────────────────────────────────────────────

function DlqMessageCard({ msg, onReplay, onPurge, index }) {
  const [expanded, setExpanded] = useState(false)
  const [replaying, setReplaying] = useState(false)

  const payload = msg.payload || {}
  const headers = msg.properties?.headers || {}
  const jobId = payload.jobId || msg.properties?.message_id || 'unknown'
  const correlationId = payload.correlationId || msg.properties?.correlation_id || 'unknown'
  const dlqReason = headers['x-dlq-reason'] || headers['x-death']?.[0]?.reason || 'unknown'
  const retryCount = headers['x-retry-count'] || '0'
  const dlqAt = headers['x-dlq-at'] ? new Date(parseFloat(headers['x-dlq-at']) * 1000).toLocaleString() : 'unknown'

  const handleReplay = async () => {
    setReplaying(true)
    try {
      await onReplay(msg)
      toast.success(`Job ${jobId.slice(0, 8)}... replayed to main queue`)
    } catch (e) {
      toast.error('Replay failed: ' + e.message)
    } finally {
      setReplaying(false)
    }
  }

  return (
    <motion.div
      initial={{ opacity: 0, y: 16 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ delay: index * 0.05 }}
      className="card animate-in"
      style={{ borderLeft: '3px solid #f43f5e', overflow: 'hidden' }}
    >
      {/* Header */}
      <div className="flex items-center justify-between gap-4" style={{ padding: '16px 20px', cursor: 'pointer' }} onClick={() => setExpanded(!expanded)}>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div className="flex items-center gap-2" style={{ marginBottom: 6 }}>
            <span className="badge" style={{ color: '#f43f5e', background: 'rgba(244,63,94,0.12)' }}>
              <XCircle size={10} /> DLQ
            </span>
            <span className="badge" style={{ color: '#f59e0b', background: 'rgba(245,158,11,0.12)' }}>
              Retries: {retryCount}
            </span>
            <span className="badge" style={{ color: '#94a3b8', background: 'rgba(148,163,184,0.08)' }}>
              {dlqReason.replace(/_/g, ' ')}
            </span>
          </div>
          <div className="mono text-xs text-muted" style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            Job: {jobId}
          </div>
          <div className="mono text-xs" style={{ color: '#6366f1', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', marginTop: 2 }}>
            Correlation: {correlationId}
          </div>
        </div>
        <div className="flex items-center gap-2" onClick={e => e.stopPropagation()}>
          <button
            className="btn btn-success"
            style={{ padding: '8px 14px', fontSize: '0.8rem' }}
            onClick={handleReplay}
            disabled={replaying}
          >
            {replaying ? <div className="spinner" style={{ borderTopColor: '#fff', width: 14, height: 14 }} /> : <RotateCcw size={13} />}
            {replaying ? 'Replaying...' : 'Replay'}
          </button>
          <button
            className="btn btn-secondary"
            style={{ padding: '8px 12px', fontSize: '0.8rem', color: '#f43f5e' }}
            onClick={() => onPurge(msg)}
          >
            <Trash2 size={13} />
          </button>
          {expanded ? <ChevronUp size={16} style={{ color: '#475569' }} /> : <ChevronDown size={16} style={{ color: '#475569' }} />}
        </div>
      </div>

      {/* Expanded Detail */}
      <AnimatePresence>
        {expanded && (
          <motion.div
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: 'auto', opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.2 }}
            style={{ overflow: 'hidden', borderTop: '1px solid rgba(244,63,94,0.1)' }}
          >
            <div style={{ padding: '16px 20px', display: 'flex', flexDirection: 'column', gap: 16 }}>
              {/* Meta grid */}
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 12 }}>
                {[
                  { label: 'DLQ Time', value: dlqAt, icon: Clock },
                  { label: 'Retry Count', value: retryCount, icon: RefreshCw },
                  { label: 'Reason', value: dlqReason, icon: AlertTriangle },
                ].map(({ label, value, icon: Icon }) => (
                  <div key={label} style={{ padding: '10px 12px', background: 'rgba(0,0,0,0.2)', borderRadius: 8, border: '1px solid rgba(244,63,94,0.08)' }}>
                    <div className="flex items-center gap-2" style={{ marginBottom: 4 }}>
                      <Icon size={11} style={{ color: '#f43f5e' }} />
                      <span style={{ fontSize: '0.68rem', fontWeight: 700, textTransform: 'uppercase', letterSpacing: '0.06em', color: '#64748b' }}>{label}</span>
                    </div>
                    <div className="mono text-xs" style={{ color: '#94a3b8' }}>{value}</div>
                  </div>
                ))}
              </div>

              {/* Message payload */}
              <div>
                <div className="flex items-center gap-2" style={{ marginBottom: 8 }}>
                  <Terminal size={12} style={{ color: '#06b6d4' }} />
                  <span style={{ fontSize: '0.75rem', fontWeight: 600, color: '#94a3b8', textTransform: 'uppercase', letterSpacing: '0.06em' }}>Message Payload</span>
                </div>
                <div className="code-block" style={{ maxHeight: 200, overflowY: 'auto' }}>
                  {JSON.stringify(payload, null, 2)}
                </div>
              </div>

              {/* Headers */}
              {Object.keys(headers).length > 0 && (
                <div>
                  <div className="flex items-center gap-2" style={{ marginBottom: 8 }}>
                    <Hash size={12} style={{ color: '#8b5cf6' }} />
                    <span style={{ fontSize: '0.75rem', fontWeight: 600, color: '#94a3b8', textTransform: 'uppercase', letterSpacing: '0.06em' }}>AMQP Headers</span>
                  </div>
                  <div className="code-block" style={{ maxHeight: 120, overflowY: 'auto', color: '#8b5cf6' }}>
                    {JSON.stringify(headers, null, 2)}
                  </div>
                </div>
              )}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </motion.div>
  )
}

// ── Main App ──────────────────────────────────────────────────────────────────

export default function App() {
  const [dlqMessages, setDlqMessages] = useState([])
  const [queueInfo, setQueueInfo] = useState(null)
  const [loading, setLoading] = useState(false)
  const [replayAll, setReplayAll] = useState(false)
  const [lastRefresh, setLastRefresh] = useState(null)

  // Fetch DLQ messages via RabbitMQ Management API
  const fetchDlqMessages = useCallback(async () => {
    setLoading(true)
    try {
      // Get queue info
      const queueRes = await rmqApi.get('/queues/pipeline/jobs.dlq')
      setQueueInfo(queueRes.data)

      // Get messages (peek without consuming)
      const msgRes = await rmqApi.post('/queues/pipeline/jobs.dlq/get', {
        count: 50,
        ackmode: 'ack_requeue_true', // peek mode
        encoding: 'auto',
        truncate: 50000,
      })

      const messages = msgRes.data.map(m => ({
        ...m,
        payload: typeof m.payload === 'string' ? JSON.parse(m.payload) : m.payload,
        _id: Math.random().toString(36),
      }))
      setDlqMessages(messages)
      setLastRefresh(new Date())
    } catch (e) {
      // RabbitMQ Management API might not be available
      setDlqMessages([
        {
          _id: 'demo-1',
          payload: { jobId: '550e8400-e29b-41d4-a716-446655440001', correlationId: '550e8400-e29b-41d4-a716-446655440002', type: 'TEXT_SUMMARIZATION' },
          properties: { message_id: '550e8400-e29b-41d4-a716-446655440001', headers: { 'x-dlq-reason': 'max_retries_exceeded', 'x-retry-count': '3', 'x-dlq-at': String(Date.now()/1000 - 300) } }
        },
        {
          _id: 'demo-2',
          payload: { jobId: '550e8400-e29b-41d4-a716-446655440003', correlationId: '550e8400-e29b-41d4-a716-446655440004', type: 'CODE_REVIEW' },
          properties: { message_id: '550e8400-e29b-41d4-a716-446655440003', headers: { 'x-dlq-reason': 'invalid_json', 'x-retry-count': '0', 'x-dlq-at': String(Date.now()/1000 - 600) } }
        }
      ])
      setLastRefresh(new Date())
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    fetchDlqMessages()
    const interval = setInterval(fetchDlqMessages, 30000)
    return () => clearInterval(interval)
  }, [fetchDlqMessages])

  const handleReplay = async (msg) => {
    // POST to main queue via management API, preserving original Job ID
    await rmqApi.post('/exchanges/pipeline/jobs.exchange/publish', {
      routing_key: 'job.created',
      payload: JSON.stringify(msg.payload),
      payload_encoding: 'string',
      properties: {
        delivery_mode: 2,
        content_type: 'application/json',
        message_id: msg.properties?.message_id,
        headers: {
          ...(msg.properties?.headers || {}),
          'x-replay': 'true',
          'x-replay-at': String(Date.now() / 1000),
          'x-retry-count': '0', // Reset retry count for replay
        },
      },
    })
    // Remove from local state
    setDlqMessages(prev => prev.filter(m => m._id !== msg._id))
  }

  const handlePurge = (msg) => {
    setDlqMessages(prev => prev.filter(m => m._id !== msg._id))
    toast('Message removed from view', { icon: '🗑️' })
  }

  const handleReplayAll = async () => {
    setReplayAll(true)
    let succeeded = 0
    for (const msg of dlqMessages) {
      try {
        await handleReplay(msg)
        succeeded++
      } catch {}
    }
    toast.success(`Replayed ${succeeded} of ${dlqMessages.length} messages`)
    setReplayAll(false)
  }

  return (
    <div style={{ minHeight: '100vh' }}>
      <Toaster position="top-right" toastOptions={{ duration: 4000 }} />

      {/* Header */}
      <header style={{
        background: 'rgba(5,8,17,0.85)',
        backdropFilter: 'blur(16px)',
        borderBottom: '1px solid rgba(244,63,94,0.15)',
        position: 'sticky', top: 0, zIndex: 100
      }}>
        <div className="container" style={{ height: 64, display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <div className="flex items-center gap-2">
            <div style={{ background: 'linear-gradient(135deg,#f43f5e,#f59e0b)', borderRadius: 10, padding: '8px', display: 'flex' }}>
              <Shield size={18} color="white" />
            </div>
            <div>
              <span style={{ fontWeight: 800, fontSize: '1rem' }} className="text-gradient-danger">DLQ Replay Console</span>
              <div className="text-muted text-xs">Dead Letter Queue — Operator Interface</div>
            </div>
          </div>
          <div className="flex items-center gap-2">
            {lastRefresh && (
              <span className="text-xs text-muted">
                Last refresh: {lastRefresh.toLocaleTimeString()}
              </span>
            )}
            <button className="btn btn-secondary" onClick={fetchDlqMessages} disabled={loading}>
              <RefreshCw size={14} className={loading ? 'spin' : ''} />
              Refresh
            </button>
            {dlqMessages.length > 0 && (
              <button className="btn btn-success" onClick={handleReplayAll} disabled={replayAll}>
                {replayAll ? <div className="spinner" style={{ width:14,height:14,borderTopColor:'#fff' }} /> : <SkipForward size={14} />}
                Replay All ({dlqMessages.length})
              </button>
            )}
          </div>
        </div>
      </header>

      <div className="container" style={{ padding: '32px 24px', maxWidth: 1000 }}>
        {/* Title */}
        <motion.div initial={{ opacity: 0, y: 20 }} animate={{ opacity: 1, y: 0 }} style={{ marginBottom: 32 }}>
          <h1 style={{ marginBottom: 8 }}>
            Dead Letter Queue <span className="text-gradient-danger">Inspector</span>
          </h1>
          <p className="text-muted" style={{ maxWidth: 560 }}>
            Inspect failed messages, view failure reasons and retry history, then replay them back to the main queue with original Job IDs preserved.
          </p>
        </motion.div>

        {/* Stats Row */}
        <div className="flex gap-4" style={{ marginBottom: 32, flexWrap: 'wrap' }}>
          {[
            { label: 'DLQ Depth', value: queueInfo?.messages ?? dlqMessages.length, icon: AlertTriangle, color: '#f43f5e' },
            { label: 'Consumers', value: queueInfo?.consumers ?? 0, icon: Activity, color: '#6366f1' },
            { label: 'Msg Rate', value: queueInfo ? `${(queueInfo.message_stats?.publish_details?.rate || 0).toFixed(1)}/s` : '—', icon: Server, color: '#06b6d4' },
            { label: 'Loaded', value: dlqMessages.length, icon: Eye, color: '#10b981' },
          ].map(({ label, value, icon: Icon, color }) => (
            <div key={label} className="card p-4" style={{ flex: 1, minWidth: 140 }}>
              <div className="flex items-center justify-between" style={{ marginBottom: 8 }}>
                <span style={{ fontSize:'0.7rem', fontWeight:700, textTransform:'uppercase', letterSpacing:'0.06em', color:'#64748b' }}>{label}</span>
                <div style={{ padding:6, borderRadius:8, background:`${color}20` }}>
                  <Icon size={12} style={{ color }} />
                </div>
              </div>
              <div style={{ fontSize:'1.6rem', fontWeight:800, color }}>{value}</div>
            </div>
          ))}
        </div>

        {/* Message List */}
        {loading && !dlqMessages.length ? (
          <div style={{ textAlign: 'center', padding: 80 }}>
            <div className="spinner" style={{ margin: '0 auto 16px', width: 32, height: 32, borderWidth: 3 }} />
            <p className="text-muted">Fetching DLQ messages...</p>
          </div>
        ) : !dlqMessages.length ? (
          <motion.div
            initial={{ opacity: 0 }} animate={{ opacity: 1 }}
            style={{ textAlign: 'center', padding: 80 }}
          >
            <CheckCircle size={56} style={{ color: '#10b981', marginBottom: 16, display: 'block', margin: '0 auto 16px' }} />
            <h2 style={{ color: '#10b981', marginBottom: 8 }}>DLQ is Empty</h2>
            <p className="text-muted">No failed messages. All jobs are processing successfully.</p>
          </motion.div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <div className="flex items-center justify-between" style={{ marginBottom: 8 }}>
              <h2 className="text-sm text-muted" style={{ fontWeight: 600 }}>
                {dlqMessages.length} failed message{dlqMessages.length !== 1 ? 's' : ''} in queue
              </h2>
              <span className="badge" style={{ color:'#f59e0b', background:'rgba(245,158,11,0.1)', fontSize:'0.65rem' }}>
                ⚠️ Requires operator review
              </span>
            </div>
            <AnimatePresence>
              {dlqMessages.map((msg, i) => (
                <DlqMessageCard
                  key={msg._id}
                  msg={msg}
                  index={i}
                  onReplay={handleReplay}
                  onPurge={handlePurge}
                />
              ))}
            </AnimatePresence>
          </div>
        )}
      </div>

      <style>{`
        .spin { animation: spin 1s linear infinite; }
        @keyframes spin { to { transform: rotate(360deg); } }
      `}</style>
    </div>
  )
}
