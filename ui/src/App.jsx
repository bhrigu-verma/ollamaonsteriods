import { useState, useEffect, useRef, useCallback } from 'react'

const CORTEX = '/api' // proxied by Vite → http://127.0.0.1:11435
const DEFAULT_MODEL = 'llama3.2:3b'

function genId() {
  return Math.random().toString(36).slice(2, 10)
}

function useStats() {
  const [stats, setStats] = useState({ conversations: 0, messages: 0, facts: 0, summaries: 0 })
  const refresh = useCallback(() => {
    fetch(`${CORTEX}/cortex/stats`)
      .then(r => r.json())
      .then(setStats)
      .catch(() => {})
  }, [])
  useEffect(() => { refresh() }, [refresh])
  return [stats, refresh]
}

function useConversations() {
  const [convs, setConvs] = useState([])
  const refresh = useCallback(() => {
    fetch(`${CORTEX}/cortex/conversations`)
      .then(r => r.json())
      .then(d => setConvs(d.conversations || []))
      .catch(() => {})
  }, [])
  useEffect(() => { refresh() }, [refresh])
  return [convs, refresh]
}

function useModels() {
  const [models, setModels] = useState([DEFAULT_MODEL])
  useEffect(() => {
    fetch(`${CORTEX}/v1/models`)
      .then(r => r.json())
      .then(d => {
        const names = (d.data || []).map(m => m.id)
        if (names.length) setModels(names)
      })
      .catch(() => {})
  }, [])
  return models
}

function useHealth() {
  const [online, setOnline] = useState(false)
  useEffect(() => {
    const check = () =>
      fetch(`${CORTEX}/cortex/health`)
        .then(r => r.json())
        .then(d => setOnline(d.status === 'ok'))
        .catch(() => setOnline(false))
    check()
    const t = setInterval(check, 5000)
    return () => clearInterval(t)
  }, [])
  return online
}

export default function App() {
  const [stats, refreshStats] = useStats()
  const [convs, refreshConvs] = useConversations()
  const models = useModels()
  const online = useHealth()

  const [activeConvId, setActiveConvId] = useState(null)
  const [messages, setMessages] = useState([])
  const [model, setModel] = useState(DEFAULT_MODEL)
  const [input, setInput] = useState('')
  const [loading, setLoading] = useState(false)
  const bottomRef = useRef(null)
  const textareaRef = useRef(null)

  // scroll to bottom on new message
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  // auto-resize textarea
  useEffect(() => {
    const el = textareaRef.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = Math.min(el.scrollHeight, 160) + 'px'
  }, [input])

  function newChat() {
    const id = 'conv-' + genId()
    setActiveConvId(id)
    setMessages([])
  }

  function openConv(conv) {
    setActiveConvId(conv.id)
    setMessages([]) // messages aren't fetched back yet – start fresh display
  }

  async function send() {
    const text = input.trim()
    if (!text || loading) return

    const convId = activeConvId || (() => { const id = 'conv-' + genId(); setActiveConvId(id); return id })()
    setInput('')

    const userMsg = { role: 'user', content: text, id: genId() }
    setMessages(prev => [...prev, userMsg])
    setLoading(true)

    const thinkingId = genId()
    setMessages(prev => [...prev, { role: 'assistant', content: '…', id: thinkingId, thinking: true }])

    try {
      const res = await fetch(`${CORTEX}/v1/chat/completions`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          model,
          stream: false,
          cortex_conversation_id: convId,
          messages: [{ role: 'user', content: text }],
        }),
      })

      const data = await res.json()

      if (data.error) {
        setMessages(prev => prev.map(m =>
          m.id === thinkingId
            ? { ...m, content: `❌ Error: ${data.error.message}`, thinking: false }
            : m
        ))
      } else {
        const reply = data.choices?.[0]?.message?.content ?? '(empty response)'
        setMessages(prev => prev.map(m =>
          m.id === thinkingId
            ? { ...m, content: reply, thinking: false }
            : m
        ))
      }
    } catch (err) {
      setMessages(prev => prev.map(m =>
        m.id === thinkingId
          ? { ...m, content: `❌ Network error: ${err.message}`, thinking: false }
          : m
      ))
    } finally {
      setLoading(false)
      refreshStats()
      refreshConvs()
    }
  }

  function handleKey(e) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      send()
    }
  }

  return (
    <div className="layout">
      {/* ── Sidebar ─────────────────────────────────── */}
      <aside className="sidebar">
        <div className="sidebar-header">
          <h1>🧠 <span>Cortex</span></h1>
          <p>
            <span className={`status-dot ${online ? 'online' : 'offline'}`} />
            {online ? 'Connected to Cortex :11435' : 'Cortex offline'}
          </p>
        </div>

        <div className="stats-bar">
          <div className="stat"><div className="val">{stats.conversations}</div><div className="lbl">Convos</div></div>
          <div className="stat"><div className="val">{stats.messages}</div><div className="lbl">Msgs</div></div>
          <div className="stat"><div className="val">{stats.facts}</div><div className="lbl">Facts</div></div>
          <div className="stat"><div className="val">{stats.summaries}</div><div className="lbl">Sums</div></div>
        </div>

        <button className="new-chat-btn" onClick={newChat}>+ New Chat</button>

        <div className="sidebar-section-title">Recent Conversations</div>
        <div className="conv-list">
          {convs.length === 0 && (
            <div style={{ fontSize: 12, color: '#444', padding: '8px 8px' }}>No conversations yet</div>
          )}
          {convs.map(c => (
            <div
              key={c.id}
              className={`conv-item${activeConvId === c.id ? ' active' : ''}`}
              onClick={() => openConv(c)}
            >
              <div className="conv-title">{c.title || c.id}</div>
              <div className="conv-meta">{c.message_count} msgs · {c.id.slice(0, 12)}</div>
            </div>
          ))}
        </div>
      </aside>

      {/* ── Main ──────────────────────────────────────── */}
      <main className="main">
        <div className="topbar">
          <span className="conv-id">
            {activeConvId ? `conv: ${activeConvId}` : 'No active conversation'}
          </span>
          <select
            className="model-badge"
            value={model}
            onChange={e => setModel(e.target.value)}
            style={{ background: '#1e1e1e', border: '1px solid #2e2e2e', color: '#888', cursor: 'pointer', outline: 'none', borderRadius: 20, padding: '4px 12px', fontSize: 12 }}
          >
            {models.map(m => <option key={m} value={m}>{m}</option>)}
          </select>
        </div>

        <div className="messages">
          {messages.length === 0 && (
            <div className="empty-state">
              <div className="icon">🧠</div>
              <h2>Infinite Memory</h2>
              <p>Start chatting — Cortex remembers everything across sessions.</p>
            </div>
          )}

          {messages.map(msg => (
            <div key={msg.id} className={`msg ${msg.role}${msg.thinking ? ' thinking' : ''}`}>
              <div className="avatar">{msg.role === 'user' ? '👤' : '🤖'}</div>
              <div className="bubble">{msg.content}</div>
            </div>
          ))}
          <div ref={bottomRef} />
        </div>

        <div className="input-area">
          <div className="input-row">
            <textarea
              ref={textareaRef}
              rows={1}
              placeholder="Ask anything… Cortex remembers your context."
              value={input}
              onChange={e => setInput(e.target.value)}
              onKeyDown={handleKey}
              disabled={loading}
            />
            <button className="send-btn" onClick={send} disabled={loading || !input.trim()}>
              {loading ? '⏳' : '↑'}
            </button>
          </div>
          <div className="input-hint">Enter to send · Shift+Enter for newline · Memory is persisted automatically</div>
        </div>
      </main>
    </div>
  )
}
