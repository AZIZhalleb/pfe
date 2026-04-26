import { useCallback, useEffect, useRef, useState } from 'react'
import './App.css'

const API_BASE = import.meta.env.VITE_API_URL ?? 'http://127.0.0.1:18080'

async function fetchJSON(path, options) {
  let res
  try {
    res = await fetch(`${API_BASE}${path}`, {
      headers: { 'Content-Type': 'application/json', ...options?.headers },
      ...options,
    })
  } catch {
    throw new Error(
      `Connexion impossible vers ${API_BASE}. Démarre l’API (terminal : uvicorn dans le dossier backend), puis réessaie.`,
    )
  }
  const text = await res.text()
  let data = null
  if (text) {
    try {
      data = JSON.parse(text)
    } catch {
      throw new Error(
        `Réponse inattendue (HTTP ${res.status}). L’URL ${API_BASE} est-elle bien ton backend FastAPI ?`,
      )
    }
  }
  if (!res.ok) {
    const detail = data?.detail ?? res.statusText
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail))
  }
  return data
}

async function uploadCsv(file, defaultSource = 'csv') {
  const fd = new FormData()
  fd.append('file', file)
  const res = await fetch(
    `${API_BASE}/collect/csv?default_source=${encodeURIComponent(defaultSource)}`,
    { method: 'POST', body: fd },
  )
  const text = await res.text()
  const data = text ? JSON.parse(text) : null
  if (!res.ok) {
    const detail = data?.detail ?? res.statusText
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail))
  }
  return data
}

function formatDate(iso) {
  if (!iso) return ''
  try {
    return new Date(iso).toLocaleString()
  } catch {
    return iso
  }
}

function StatBlock({ title, mapObj }) {
  const entries = Object.entries(mapObj || {})
  if (entries.length === 0) return null
  return (
    <div className="stat-block">
      <h4>{title}</h4>
      <ul className="stat-list">
        {entries.map(([k, v]) => (
          <li key={k}>
            <span>{k}</span> <strong>{v}</strong>
          </li>
        ))}
      </ul>
    </div>
  )
}

export default function App() {
  const [items, setItems] = useState([])
  const [stats, setStats] = useState(null)
  const [source, setSource] = useState('formulaire')
  const [customerEmail, setCustomerEmail] = useState('')
  const [customerPhone, setCustomerPhone] = useState('')
  const [rawText, setRawText] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)
  const [lastResult, setLastResult] = useState(null)
  const [fbLoading, setFbLoading] = useState(false)
  const [fbSummary, setFbSummary] = useState(null)
  const [csvLoading, setCsvLoading] = useState(false)
  const [csvSummary, setCsvSummary] = useState(null)
  const [botText, setBotText] = useState('')
  const [botPreview, setBotPreview] = useState(null)
  const [botLastQuery, setBotLastQuery] = useState('')
  const [botLoading, setBotLoading] = useState(false)
  const [botDispatchLoading, setBotDispatchLoading] = useState(false)
  const [botDispatchResult, setBotDispatchResult] = useState(null)
  const [botEmailInput, setBotEmailInput] = useState('')
  const [botPhoneInput, setBotPhoneInput] = useState('')
  const [selectedBotAction, setSelectedBotAction] = useState(null)
  const botResultRef = useRef(null)
  const [detailOpen, setDetailOpen] = useState(false)
  const [detail, setDetail] = useState(null)
  const [detailLoading, setDetailLoading] = useState(false)

  const load = useCallback(async () => {
    setError(null)
    const [listData, statsData] = await Promise.all([
      fetchJSON('/feedbacks?limit=200'),
      fetchJSON('/feedbacks/stats/summary'),
    ])
    setItems(listData)
    setStats(statsData)
  }, [])

  useEffect(() => {
    load().catch((e) => setError(e.message))
  }, [load])

  useEffect(() => {
    if (botPreview && botResultRef.current) {
      botResultRef.current.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
    }
  }, [botPreview])

  async function openDetail(id) {
    setDetailOpen(true)
    setDetail(null)
    setDetailLoading(true)
    setError(null)
    try {
      const d = await fetchJSON(`/feedbacks/${id}`)
      setDetail(d)
    } catch (e) {
      setError(e.message)
      setDetailOpen(false)
    } finally {
      setDetailLoading(false)
    }
  }

  async function handleSubmit(e) {
    e.preventDefault()
    setLoading(true)
    setError(null)
    setLastResult(null)
    try {
      const created = await fetchJSON('/feedbacks', {
        method: 'POST',
        body: JSON.stringify({
          source,
          raw_text: rawText,
          customer_email: customerEmail || null,
          customer_phone: customerPhone || null,
        }),
      })
      setLastResult(created)
      setRawText('')
      setCustomerEmail('')
      setCustomerPhone('')
      await load()
    } catch (err) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="app">
      <header className="header">
        <h1>Retours clients</h1>
        <p className="subtitle">
          Collecte (CSV, Facebook API) → NLP (Ollama/Mistral local, OpenAI ou mots-clés) → workflow (promo, e-mail, SMS,
          alerte)
        </p>
      </header>

      {error ? (
        <div className="banner-error" role="alert">
          <p className="msg error banner-error-text">{error}</p>
          <button type="button" className="btn ghost banner-error-dismiss" onClick={() => setError(null)}>
            Fermer
          </button>
        </div>
      ) : null}

      {stats ? (
        <section className="panel stats-panel">
          <h2>Tableau de bord</h2>
          <p className="stat-total">
            Total retours : <strong>{stats.total}</strong>
          </p>
          <div className="stat-grid">
            <StatBlock title="Par catégorie" mapObj={stats.by_category} />
            <StatBlock title="Par urgence" mapObj={stats.by_urgency} />
            <StatBlock title="Par sentiment" mapObj={stats.by_sentiment} />
          </div>
        </section>
      ) : null}

      <section className="panel">
        <h2>Assistant (aperçu NLP / bot)</h2>
        <p className="fb-help">
          Analyse le texte <strong>sans l’enregistrer</strong> — même moteur que pour les retours (OpenAI si clé,
          sinon mots-clés). Chaque texte peut donner un résultat différent (catégorie / urgence / sentiment) : regarde
          le bloc sous le bouton après chaque clic.
        </p>
        <label className="field">
          <span>Message à analyser</span>
          <textarea
            value={botText}
            onChange={(e) => setBotText(e.target.value)}
            rows={3}
            placeholder="Ex. Colis en retard, je suis très mécontent."
          />
        </label>
        <button
          type="button"
          className="btn primary"
          disabled={botLoading || !botText.trim()}
          onClick={async () => {
            const q = botText.trim()
            if (!q) return
            setBotLoading(true)
            setError(null)
            try {
              const p = await fetchJSON('/collect/bot/analyze-with-actions', {
                method: 'POST',
                body: JSON.stringify({ text: q }),
              })
              setBotPreview(p)
              setBotLastQuery(q)
              setBotDispatchResult(null)
              setBotEmailInput('')
              setBotPhoneInput('')
              setSelectedBotAction(null)
            } catch (e) {
              setError(e.message)
            } finally {
              setBotLoading(false)
            }
          }}
        >
          {botLoading ? 'Analyse…' : 'Analyser'}
        </button>
        {botLoading ? <p className="meta bot-loading">Analyse en cours…</p> : null}
        {botPreview ? (
          <div ref={botResultRef} className="bot-result-box" role="status">
            <h3 className="bot-result-title">Résultat de l’analyse</h3>
            <p className="bot-analyzed-text">
              <strong>Texte analysé :</strong> {botLastQuery || '—'}
            </p>
            <p className="meta bot-preview-meta">
              <strong>Catégorie :</strong> {botPreview.category} · <strong>Urgence :</strong> {botPreview.urgency} ·{' '}
              <strong>Sentiment :</strong> {botPreview.sentiment}
            </p>
            <p className="meta bot-source-hint">
              {(botPreview.categorization_source ?? 'keywords') === 'ollama'
                ? 'Moteur : Ollama (Mistral local) + mots-clés'
                : (botPreview.categorization_source ?? '') === 'ollama_failed'
                  ? 'Moteur : mots-clés uniquement (Ollama indisponible — lance Ollama et `ollama pull mistral`, voir le terminal).'
                  : (botPreview.categorization_source ?? 'keywords') === 'openai'
                    ? 'Moteur : OpenAI + mots-clés'
                    : (botPreview.categorization_source ?? '') === 'openai_failed'
                      ? 'Moteur : mots-clés uniquement (appel OpenAI en échec — regarde le terminal du backend).'
                      : 'Moteur : mots-clés uniquement (active USE_OLLAMA_CATEGORIZATION=true ou une clé OpenAI).'}
            </p>
            <h4>Moteur de regles (actions proposees)</h4>
            <ul className="actions">
              {botPreview.actions?.map((action, idx) => (
                <li key={`${action.action_type}-${idx}`}>
                  <button
                    type="button"
                    className="btn ghost"
                    onClick={() => {
                      setSelectedBotAction(action)
                      setBotDispatchResult(null)
                    }}
                  >
                    <span className="badge">{action.action_type}</span> {action.detail}
                  </button>
                </li>
              ))}
            </ul>
            {selectedBotAction ? (
              <p className="meta">
                Action selectionnee: <strong>{selectedBotAction.action_type}</strong> - {selectedBotAction.title}
              </p>
            ) : null}
            {selectedBotAction?.requires_email ? (
              <label className="field">
                <span>Email client</span>
                <input
                  type="email"
                  value={botEmailInput}
                  onChange={(e) => setBotEmailInput(e.target.value)}
                  placeholder="client@example.com"
                />
              </label>
            ) : null}
            {selectedBotAction?.requires_phone ? (
              <label className="field">
                <span>Numero client</span>
                <input
                  value={botPhoneInput}
                  onChange={(e) => setBotPhoneInput(e.target.value)}
                  placeholder="+216XXXXXXXX"
                />
              </label>
            ) : null}
            <button
              type="button"
              className="btn primary"
              disabled={
                botDispatchLoading ||
                !selectedBotAction ||
                (selectedBotAction.requires_email && !botEmailInput.trim()) ||
                (selectedBotAction.requires_phone && !botPhoneInput.trim())
              }
              onClick={async () => {
                if (!botPreview || !selectedBotAction) return
                setBotDispatchLoading(true)
                setError(null)
                try {
                  const res = await fetchJSON('/collect/bot/dispatch-actions', {
                    method: 'POST',
                    body: JSON.stringify({
                      text: botLastQuery || botText,
                      category: botPreview.category,
                      urgency: botPreview.urgency,
                      sentiment: botPreview.sentiment,
                      selected_action_type: selectedBotAction.action_type,
                      customer_email: botEmailInput || null,
                      customer_phone: botPhoneInput || null,
                    }),
                  })
                  setBotDispatchResult(res)
                  await load()
                } catch (e) {
                  setError(e.message)
                } finally {
                  setBotDispatchLoading(false)
                }
              }}
            >
              {botDispatchLoading ? 'Execution...' : 'Confirmer et executer'}
            </button>
            {botDispatchResult?.sent_actions?.length ? (
              <>
                <h4>Execution des actions</h4>
                <ul className="actions">
                  {botDispatchResult.sent_actions.map((x, i) => (
                    <li key={`${x.action_type}-${i}`}>
                      <span className="badge">{x.action_type}</span>
                      [{x.status}] {x.detail}
                    </li>
                  ))}
                </ul>
              </>
            ) : null}
          </div>
        ) : null}
      </section>

      <section className="panel">
        <h2>Import CSV (réclamations classiques)</h2>
        <p className="fb-help">
          Fichier UTF-8 avec une colonne <code>texte</code>, <code>text</code>, <code>message</code>, etc. Optionnel
          : <code>source</code>.
        </p>
        <input
          type="file"
          accept=".csv,text/csv"
          className="file-input"
          onChange={async (e) => {
            const f = e.target.files?.[0]
            e.target.value = ''
            if (!f) return
            setCsvLoading(true)
            setCsvSummary(null)
            setError(null)
            try {
              const s = await uploadCsv(f, 'csv')
              setCsvSummary(s)
              await load()
            } catch (err) {
              setError(err.message)
            } finally {
              setCsvLoading(false)
            }
          }}
        />
        {csvLoading ? <p className="meta">Import en cours…</p> : null}
        {csvSummary ? (
          <div className="fb-result">
            <p className="meta">
              Lignes : <strong>{csvSummary.rows_total}</strong> · Importés : <strong>{csvSummary.imported}</strong> ·
              Ignorés (doublons) : <strong>{csvSummary.skipped}</strong>
            </p>
            {csvSummary.errors?.length ? (
              <ul className="csv-errors">
                {csvSummary.errors.map((x, i) => (
                  <li key={i}>{x}</li>
                ))}
              </ul>
            ) : null}
          </div>
        ) : null}
      </section>

      <section className="panel">
        <h2>Facebook — dernier post</h2>
        <p className="fb-help">
          API Meta (pas de scraping). Configure <code>FACEBOOK_PAGE_ID</code> et{' '}
          <code>FACEBOOK_ACCESS_TOKEN</code> dans <code>backend/.env</code>.
        </p>
        <button
          type="button"
          className="btn primary"
          disabled={fbLoading}
          onClick={async () => {
            setFbLoading(true)
            setError(null)
            setFbSummary(null)
            try {
              const data = await fetchJSON('/collect/facebook/latest-post-comments', { method: 'POST' })
              setFbSummary(data)
              await load()
            } catch (err) {
              setError(err.message)
            } finally {
              setFbLoading(false)
            }
          }}
        >
          {fbLoading ? 'Import Meta…' : 'Importer les commentaires (dernier post)'}
        </button>
        {fbSummary ? (
          <div className="fb-result">
            <p className="meta">
              <strong>Post :</strong> {fbSummary.post_id ?? '—'} — {fbSummary.post_preview ?? '(sans texte)'}
            </p>
            <p className="meta">
              Commentaires lus : <strong>{fbSummary.comments_total}</strong> · Nouveaux :{' '}
              <strong>{fbSummary.imported}</strong> · Déjà connus : <strong>{fbSummary.skipped}</strong>
            </p>
          </div>
        ) : null}
      </section>

      <section className="panel">
        <h2>Nouveau retour</h2>
        <form className="form" onSubmit={handleSubmit}>
          <label className="field">
            <span>Source</span>
            <input
              value={source}
              onChange={(e) => setSource(e.target.value)}
              placeholder="ex. email, twitter, formulaire"
              maxLength={64}
              required
            />
          </label>
          <label className="field">
            <span>Texte du client</span>
            <textarea
              value={rawText}
              onChange={(e) => setRawText(e.target.value)}
              rows={5}
              placeholder="Collez ici la réclamation ou l’avis…"
              required
            />
          </label>
          <label className="field">
            <span>Email client (reel)</span>
            <input
              type="email"
              value={customerEmail}
              onChange={(e) => setCustomerEmail(e.target.value)}
              placeholder="client@example.com"
            />
          </label>
          <label className="field">
            <span>Telephone client (reel)</span>
            <input
              value={customerPhone}
              onChange={(e) => setCustomerPhone(e.target.value)}
              placeholder="+216XXXXXXXX"
            />
          </label>
          <button type="submit" className="btn primary" disabled={loading}>
            {loading ? 'Traitement…' : 'Enregistrer et analyser'}
          </button>
        </form>

        {lastResult ? (
          <div className="result">
            <h3>Dernier résultat</h3>
            <p className="meta">
              <strong>Catégorie :</strong> {lastResult.category} · <strong>Urgence :</strong> {lastResult.urgency} ·{' '}
              <strong>Sentiment :</strong> {lastResult.sentiment}
            </p>
            <ul className="actions">
              {lastResult.workflow_logs?.map((log) => (
                <li key={log.id}>
                  <span className="badge">{log.action_type}</span>
                  {log.detail}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
      </section>

      <section className="panel">
        <div className="panel-head">
          <h2>Historique</h2>
          <button type="button" className="btn ghost" onClick={() => load().catch((e) => setError(e.message))}>
            Actualiser
          </button>
        </div>
        {items.length === 0 ? (
          <p className="empty">Aucun retour pour l’instant.</p>
        ) : (
          <ul className="list">
            {items.map((f) => (
              <li
                key={f.id}
                className="card card-click"
                role="button"
                tabIndex={0}
                onClick={() => openDetail(f.id)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault()
                    openDetail(f.id)
                  }
                }}
              >
                <div className="card-top">
                  <span className="badge muted">{f.source}</span>
                  <time dateTime={f.created_at}>{formatDate(f.created_at)}</time>
                </div>
                <p className="card-text">{f.raw_text}</p>
                <div className="tags">
                  <span>{f.category}</span>
                  <span>{f.urgency}</span>
                  <span>{f.sentiment}</span>
                </div>
                <p className="card-hint">Cliquer pour le détail et les actions</p>
              </li>
            ))}
          </ul>
        )}
      </section>

      {detailOpen ? (
        <div
          className="modal-backdrop"
          role="presentation"
          onClick={() => {
            setDetailOpen(false)
            setDetail(null)
          }}
          onKeyDown={(e) => {
            if (e.key === 'Escape') {
              setDetailOpen(false)
              setDetail(null)
            }
          }}
        >
          <div
            className="modal"
            role="dialog"
            aria-modal="true"
            onClick={(e) => e.stopPropagation()}
            onKeyDown={(e) => e.stopPropagation()}
          >
            <div className="modal-head">
              <h3>{detail ? `Retour #${detail.id}` : 'Détail'}</h3>
              <button
                type="button"
                className="btn ghost modal-close"
                onClick={() => {
                  setDetailOpen(false)
                  setDetail(null)
                }}
              >
                Fermer
              </button>
            </div>
            {detailLoading ? (
              <p>Chargement…</p>
            ) : detail ? (
              <>
                <p className="meta">
                  <span className="badge muted">{detail.source}</span> · {formatDate(detail.created_at)}
                </p>
                <p className="modal-body-text">{detail.raw_text}</p>
                <p className="meta">
                  <strong>Email client :</strong> {detail.customer_email || '—'} · <strong>Telephone client :</strong>{' '}
                  {detail.customer_phone || '—'}
                </p>
                <p className="meta">
                  <strong>Catégorie :</strong> {detail.category} · <strong>Urgence :</strong> {detail.urgency} ·{' '}
                  <strong>Sentiment :</strong> {detail.sentiment}
                </p>
                <h4>Actions / workflow</h4>
                <ul className="actions">
                  {detail.workflow_logs?.map((log) => (
                    <li key={log.id}>
                      <span className="badge">{log.action_type}</span>
                      {log.detail}
                      <span className="log-time">{formatDate(log.created_at)}</span>
                    </li>
                  ))}
                </ul>
              </>
            ) : (
              <p>Impossible d’afficher le détail.</p>
            )}
          </div>
        </div>
      ) : null}
    </div>
  )
}
