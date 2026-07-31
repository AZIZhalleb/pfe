import { useEffect, useRef, useState } from 'react'
import { authHeaders } from './auth.js'
import './AssistantChat.css'

const API_BASE = import.meta.env.VITE_API_URL ?? 'http://127.0.0.1:18080'

const WELCOME =
  "Bonjour — je suis l’assistant Orange. Posez une question sur l’app ou votre historique (ex. « combien d’urgences hautes ? », « comment scraper un post ? »)."

async function postChat(message, history) {
  const res = await fetch(`${API_BASE}/chat`, {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({
      message,
      history: history.map(({ role, content }) => ({ role, content })),
    }),
  })
  const text = await res.text()
  let data = null
  try {
    data = text ? JSON.parse(text) : null
  } catch {
    data = null
  }
  if (!res.ok) {
    const detail = data?.detail
    throw new Error(
      typeof detail === 'string'
        ? detail
        : Array.isArray(detail)
          ? detail.map((d) => d.msg || JSON.stringify(d)).join(' · ')
          : text || `Erreur ${res.status}`,
    )
  }
  return data
}

export default function AssistantChat() {
  const [open, setOpen] = useState(false)
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [messages, setMessages] = useState(() => [
    { role: 'assistant', content: WELCOME, meta: null },
  ])
  const bottomRef = useRef(null)
  const inputRef = useRef(null)

  useEffect(() => {
    if (!open) return
    bottomRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
    inputRef.current?.focus()
  }, [open, messages, busy])

  async function sendMessage(event) {
    event?.preventDefault()
    const text = input.trim()
    if (!text || busy) return
    setInput('')
    setError(null)
    const historyForApi = messages
      .filter((m) => m.role === 'user' || m.role === 'assistant')
      .filter((m) => m.content !== WELCOME)
      .map(({ role, content }) => ({ role, content }))
    setMessages((prev) => [...prev, { role: 'user', content: text, meta: null }])
    setBusy(true)
    try {
      const data = await postChat(text, historyForApi)
      setMessages((prev) => [
        ...prev,
        {
          role: 'assistant',
          content: data.reply,
          meta: {
            sources_used: data.sources_used,
            model: data.model,
            rag_previews: data.rag_previews || [],
          },
        },
      ])
    } catch (err) {
      setError(err.message || 'Échec de l’assistant')
      setMessages((prev) => [
        ...prev,
        {
          role: 'assistant',
          content:
            "Je n’ai pas pu répondre. Vérifiez que l’API tourne et qu’Ollama est démarré (`ollama serve`).",
          meta: null,
        },
      ])
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className={`assistant-chat${open ? ' is-open' : ''}`}>
      {open ? (
        <section className="assistant-panel" aria-label="Assistant Orange">
          <header className="assistant-panel-head">
            <div>
              <p className="assistant-eyebrow">Orange Tunisie</p>
              <h2 className="assistant-title">Assistant</h2>
              <p className="assistant-sub">Ollama + RAG sur votre historique</p>
            </div>
            <button
              type="button"
              className="assistant-close"
              aria-label="Fermer l’assistant"
              onClick={() => setOpen(false)}
            >
              ×
            </button>
          </header>

          <div className="assistant-messages" role="log" aria-live="polite">
            {messages.map((msg, idx) => (
              <div
                key={`${msg.role}-${idx}`}
                className={`assistant-bubble assistant-bubble--${msg.role}`}
              >
                <p className="assistant-bubble-text">{msg.content}</p>
                {msg.meta?.sources_used != null ? (
                  <p className="assistant-meta">
                    RAG : {msg.meta.sources_used} retour(s)
                    {msg.meta.model ? ` · ${msg.meta.model}` : ''}
                  </p>
                ) : null}
                {msg.meta?.rag_previews?.length ? (
                  <ul className="assistant-rag-list">
                    {msg.meta.rag_previews.slice(0, 3).map((line) => (
                      <li key={line}>{line}</li>
                    ))}
                  </ul>
                ) : null}
              </div>
            ))}
            {busy ? (
              <div className="assistant-bubble assistant-bubble--assistant is-typing">
                <p className="assistant-bubble-text">Réflexion en cours…</p>
              </div>
            ) : null}
            <div ref={bottomRef} />
          </div>

          {error ? <p className="assistant-error">{error}</p> : null}

          <form className="assistant-form" onSubmit={sendMessage}>
            <label className="sr-only" htmlFor="assistant-input">
              Votre message
            </label>
            <textarea
              id="assistant-input"
              ref={inputRef}
              className="assistant-input"
              rows={2}
              value={input}
              disabled={busy}
              placeholder="Ex. Combien de retours urgents ai-je ?"
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault()
                  sendMessage()
                }
              }}
            />
            <button type="submit" className="btn primary assistant-send" disabled={busy || !input.trim()}>
              {busy ? '…' : 'Envoyer'}
            </button>
          </form>
        </section>
      ) : null}

      <button
        type="button"
        className={`assistant-fab${open ? ' is-open' : ''}`}
        aria-expanded={open}
        aria-label={open ? 'Fermer l’assistant' : 'Ouvrir l’assistant'}
        onClick={() => setOpen((v) => !v)}
      >
        {open ? '×' : '💬'}
      </button>
    </div>
  )
}
