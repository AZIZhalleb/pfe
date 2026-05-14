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

/** Actions pour lesquelles l’UI peut proposer un bouton « relancer » (e-mail / SMS). */
function fbDispatchableActionTypes(workflowLogs) {
  const out = new Set()
  for (const log of workflowLogs || []) {
    const t = String(log.action_type || '').toLowerCase()
    if (t === 'email' || t === 'sms') out.add(t)
  }
  return [...out]
}

/** Retire dates relatives « 1 j », Like, Reply, etc. (aligné sur le backend). */
function stripFbTrailingChrome(s) {
  let t = s.trim().replace(/\s+/g, ' ')
  const patterns = [
    /\s+(like|love|répondre|reply|j'aime|haha|wow|care|angry|sad)\s*$/i,
    /\s+\d+\s*(min|mins|minute|minutes|min\.|sec|secs|second|seconds|hour|hours|hr|hrs|day|days|week|weeks|semaine|semaines|sem\.?|month|months|mois|year|years|ans?|jours?|heures?)\b\.?\s*$/i,
    /\s+\d+\s*(j|h|d|w|m|s|mo|yr|y)\b\s*$/i,
    /\s+\d+[jhdmwsy]\s*$/i,
    /\s+\d+sem\.?\s*$/i,
    /\s+(most relevant|pertinents|plus pertinents)\s*$/i,
    /\s+\d{1,4}$/,
  ]
  for (let n = 0; n < 20; n++) {
    const prev = t
    for (const p of patterns) {
      t = t.replace(p, '').trim().replace(/\s+/g, ' ')
    }
    if (t === prev) break
  }
  return t
}

function trimTrailingMetaTokens(words) {
  const w = [...words]
  const junk = new Set([
    'like',
    'love',
    'reply',
    'répondre',
    'haha',
    'wow',
    'care',
    'angry',
    'sad',
    'pertinents',
    'pertinent',
  ])
  const units = new Set([
    'j',
    'h',
    'd',
    'w',
    'm',
    's',
    'mo',
    'yr',
    'y',
    'min',
    'mins',
    'sec',
    'secs',
    'jour',
    'jours',
    'heure',
    'heures',
    'semaine',
    'semaines',
    'sem',
    'sem.',
    'min.',
    'mois',
    'an',
    'ans',
  ])
  while (w.length) {
    const low = w[w.length - 1].toLowerCase()
    if (junk.has(low)) {
      w.pop()
      continue
    }
    if (
      w.length >= 2 &&
      /^\d+$/.test(w[w.length - 2]) &&
      units.has(low)
    ) {
      w.pop()
      w.pop()
      continue
    }
    if (w.length >= 2 && /^\d+$/.test(w[w.length - 2]) && /^sem\.?$/i.test(w[w.length - 1])) {
      w.pop()
      w.pop()
      continue
    }
    if (w.length >= 2 && /^\d+$/.test(w[w.length - 2]) && /^min\.?$/i.test(w[w.length - 1])) {
      w.pop()
      w.pop()
      continue
    }
    if (/^\d+\s*sem\.?$/i.test(w[w.length - 1])) {
      w.pop()
      continue
    }
    if (/^\d+[jhdmwsy]$/i.test(w[w.length - 1])) {
      w.pop()
      continue
    }
    if (/^\d+$/.test(w[w.length - 1]) && w[w.length - 1].length <= 4) {
      w.pop()
      continue
    }
    break
  }
  return w
}

/** Même heuristique que le backend (dont texte latin long + petite queue « o chay »). */
function scriptLetterCounts(s) {
  let lat = 0
  let ar = 0
  for (const c of s) {
    const cp = c.codePointAt(0)
    if ((cp >= 65 && cp <= 90) || (cp >= 97 && cp <= 122)) lat += 1
    else if (cp >= 0x0600 && cp <= 0x06ff) ar += 1
  }
  return { lat, ar }
}

function latinHeavyText(s) {
  const { lat, ar } = scriptLetterCounts(s)
  return lat >= 10 && lat >= ar * 1.2
}

function firstTwoTokensLookLikeGivenName(w0, w1) {
  const cap = (x) =>
    x &&
    x.length >= 2 &&
    x[0] === x[0].toUpperCase() &&
    x[0] !== x[0].toLowerCase()
  return cap(w0) && cap(w1)
}

function tailPairLooksLikeBadSplit(rest, lastTwo, words, full) {
  if (words.length < 4) return false
  const lt = (lastTwo || '').trim()
  const rs = (rest || '').trim()
  if (lt.length <= 6 && rs.length >= 35) return true
  if (rs.length >= 45 && lt.length <= 24 && rs.length >= lt.length * 4) return true
  const w1 = words[words.length - 2]
  const w2 = words[words.length - 1]
  if (rs.length >= 30 && w1.length <= 2 && w2.length <= 6) return true
  if (rs.length >= 40 && w1.length <= 3 && w2.length <= 4) return true
  if (latinHeavyText(full) && words.length >= 6 && lt.length < rs.length * 0.12) return true
  return false
}

function splitSeleniumLineFallback(text) {
  if (!text || typeof text !== 'string') return { author: null, body: null }
  let cleaned = stripFbTrailingChrome(text.trim())
  cleaned = cleaned.replace(/\s+\d{1,6}$/, '').trim().replace(/\s+/g, ' ')
  const words = trimTrailingMetaTokens(cleaned.split(' ').filter(Boolean))
  const full = cleaned
  if (!words.length) return { author: null, body: null }
  if (words.length >= 3) {
    const rest = words.slice(0, -2).join(' ')
    const lastTwo = words.slice(-2).join(' ')
    if (tailPairLooksLikeBadSplit(rest, lastTwo, words, full)) {
      if (words.length >= 3 && firstTwoTokensLookLikeGivenName(words[0], words[1])) {
        return {
          author: words.slice(0, 2).join(' '),
          body: words.slice(2).join(' ') || null,
        }
      }
      if (latinHeavyText(full)) {
        return { author: null, body: full }
      }
    }
    return { author: rest || null, body: lastTwo || null }
  }
  if (words.length === 2) {
    return { author: words[0], body: words[1] }
  }
  if (words.length === 1) {
    return { author: null, body: words[0] }
  }
  return { author: null, body: null }
}

/** True si le texte ressemble à une date FB ou à un bouton (pas un vrai commentaire). */
function looksLikeFbMetaOnly(s) {
  if (s == null || typeof s !== 'string' || !s.trim()) return true
  const t = s.trim()
  if (/^\d{1,4}$/.test(t)) return true
  if (/^\d+\s*[jhdmwsy]$/i.test(t)) return true
  if (/^\d+\s*sem\.?$/i.test(t)) return true
  if (/^\d+\s*min\.?$/i.test(t)) return true
  if (/^(like|reply|répondre|love|haha|wow)$/i.test(t)) return true
  return false
}

/** Clé stable pour catégoriser l’aperçu publication (hors liste des commentaires). */
const FB_POST_PREVIEW_ROW_KEY = 'post'

function buildPostPreviewParts(s) {
  if (!s) return { user: '—', comment: '—', rawText: '' }
  let user = s.post_preview_author
  let comment = s.post_preview_body
  if (looksLikeFbMetaOnly(comment)) {
    const source = stripFbTrailingChrome(
      [user, comment, s.post_preview].filter((x) => x && String(x).trim()).join(' '),
    )
    const f = splitSeleniumLineFallback(source)
    user = f.author || user
    comment = f.body || comment
  }
  if ((user == null || user === '') && (comment == null || comment === '') && s.post_preview) {
    const f = splitSeleniumLineFallback(s.post_preview)
    user = f.author
    comment = f.body
  }
  const u = user != null && user !== '' ? String(user).trim() : '—'
  const c = comment != null && comment !== '' ? String(comment).trim() : '—'
  const rawText =
    [u !== '—' ? u : '', c !== '—' ? c : ''].filter(Boolean).join('\n\n') || String(s.post_preview || '').trim()
  return { user: u, comment: c, rawText }
}

async function sha256HexPrefix(text, len = 40) {
  try {
    if (globalThis.crypto?.subtle) {
      const buf = await globalThis.crypto.subtle.digest('SHA-256', new TextEncoder().encode(text))
      const hex = [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, '0')).join('')
      return hex.slice(0, len)
    }
  } catch {
    /* file:// ou contexte sans subtle */
  }
  let h = 5381
  for (let i = 0; i < text.length; i += 1) h = (h * 33) ^ text.charCodeAt(i)
  return String(Math.abs(h >>> 0)).padStart(8, '0').repeat(5).slice(0, len)
}

/** Affichage liste : champs API ou même heuristique que le backend sur `text`. */
function scrapedCommentDisplay(item) {
  const fb = splitSeleniumLineFallback(item.text)
  const user = (item.display_author ?? fb.author)?.trim() || '—'
  const body = (item.display_body ?? fb.body ?? item.text)?.trim() || '—'
  return { user, body }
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
  const [fbScrapeUrl, setFbScrapeUrl] = useState('')
  const [fbScrapeLoading, setFbScrapeLoading] = useState(false)
  const [fbScrapeData, setFbScrapeData] = useState(null)
  const [fbScrapeRowBusy, setFbScrapeRowBusy] = useState(null)
  const [fbScrapeRowResults, setFbScrapeRowResults] = useState({})
  const [fbDispatchEmail, setFbDispatchEmail] = useState({})
  const [fbDispatchPhone, setFbDispatchPhone] = useState({})
  const [fbDispatchBusy, setFbDispatchBusy] = useState(null)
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

  async function runIaOnPostPreview() {
    if (!fbScrapeData) return
    const { rawText } = buildPostPreviewParts(fbScrapeData)
    if (!rawText.trim()) return
    setFbScrapeRowBusy(FB_POST_PREVIEW_ROW_KEY)
    setError(null)
    try {
      const ext = `fb_sel_post:${await sha256HexPrefix(`${rawText}|${fbScrapeUrl || ''}`, 40)}`
      const created = await fetchJSON('/feedbacks', {
        method: 'POST',
        body: JSON.stringify({
          source: 'facebook_scrape',
          raw_text: rawText,
          external_ref: ext,
        }),
      })
      setFbScrapeRowResults((prev) => ({ ...prev, [FB_POST_PREVIEW_ROW_KEY]: created }))
      await load()
    } catch (err) {
      setError(err.message)
    } finally {
      setFbScrapeRowBusy(null)
    }
  }

  async function runIaOnScrapedComment(item, index) {
    setFbScrapeRowBusy(index)
    setError(null)
    try {
      const created = await fetchJSON('/feedbacks', {
        method: 'POST',
        body: JSON.stringify({
          source: 'facebook_scrape',
          raw_text: item.text,
          external_ref: item.external_ref,
        }),
      })
      setFbScrapeRowResults((prev) => ({ ...prev, [index]: created }))
      await load()
    } catch (err) {
      setError(err.message)
    } finally {
      setFbScrapeRowBusy(null)
    }
  }

  async function runFbDispatch(rowIdx, actionType) {
    const r = fbScrapeRowResults[rowIdx]
    if (!r?.id) return
    setFbDispatchBusy(`${rowIdx}-${actionType}`)
    setError(null)
    try {
      const payload = { action_type: actionType }
      if (actionType === 'email') {
        const v = fbDispatchEmail[rowIdx]
        if (v != null && String(v).trim() !== '') payload.customer_email = String(v).trim()
      }
      if (actionType === 'sms') {
        const v = fbDispatchPhone[rowIdx]
        if (v != null && String(v).trim() !== '') payload.customer_phone = String(v).trim()
      }
      await fetchJSON(`/feedbacks/${r.id}/dispatch-action`, {
        method: 'POST',
        body: JSON.stringify(payload),
      })
      const full = await fetchJSON(`/feedbacks/${r.id}`)
      setFbScrapeRowResults((prev) => ({ ...prev, [rowIdx]: full }))
      await load()
    } catch (err) {
      setError(err.message)
    } finally {
      setFbDispatchBusy(null)
    }
  }

  return (
    <div className="app">
      <header className="header">
        <h1>Retours clients</h1>
        <p className="subtitle">
          <strong>Tableau de bord</strong> en tête, puis <strong>scraping Facebook</strong>, l’<strong>assistant</strong>{' '}
          (aperçu NLP), un <strong>nouveau retour</strong> manuel et l’<strong>historique</strong>. Import CSV et API
          Meta restent disponibles sous l’historique.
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

      <section className="panel fb-primary-flow">
        <h2>Scraping Facebook (Selenium)</h2>
        <p className="fb-help">
          Colle l’URL du <strong>post</strong> (pas seulement la page), puis <strong>Scraper</strong>. Pour chaque ligne,
          <strong>Catégoriser et traiter</strong> lance la même IA que le reste du projet puis le workflow (e-mail, SMS,
          promo, alerte) sur <strong>ce</strong> commentaire. Chrome doit tourner sur la machine du backend.
        </p>
        <label className="field">
          <span>URL du post Facebook</span>
          <input
            type="url"
            value={fbScrapeUrl}
            onChange={(e) => setFbScrapeUrl(e.target.value)}
            placeholder="https://www.facebook.com/…/posts/…"
            autoComplete="off"
          />
        </label>
        <button
          type="button"
          className="btn primary"
          disabled={fbScrapeLoading}
          onClick={async () => {
            setFbScrapeLoading(true)
            setError(null)
            setFbScrapeData(null)
            setFbScrapeRowResults({})
            setFbDispatchEmail({})
            setFbDispatchPhone({})
            setFbDispatchBusy(null)
            try {
              const payload = {}
              if (fbScrapeUrl.trim()) payload.post_url = fbScrapeUrl.trim()
              const data = await fetchJSON('/collect/facebook/selenium-scrape', {
                method: 'POST',
                body: JSON.stringify(payload),
              })
              setFbScrapeData(data)
            } catch (err) {
              setError(err.message)
            } finally {
              setFbScrapeLoading(false)
            }
          }}
        >
          {fbScrapeLoading ? 'Scraping…' : 'Scraper les commentaires'}
        </button>

        {fbScrapeData ? (
          <p className="meta fb-scrape-count-meta">
            <strong>{fbScrapeData.comments_total}</strong> commentaire(s) / bloc(s) détecté(s).
          </p>
        ) : null}

        {fbScrapeData ? (
          <>
            <h3 className="fb-preview-heading">Aperçu de la publication</h3>
            <p className="meta fb-preview-hint">
              Ce bloc est l’extrait du <strong>post</strong>. Les commentaires suivent en dessous — chaque ligne a son
              propre bouton <strong>Catégoriser et traiter</strong>.
            </p>
            <div className="fb-scrape-row fb-post-preview-row">
              <div className="fb-preview-dual fb-scrape-comment-dual">
                {(() => {
                  const { user, comment } = buildPostPreviewParts(fbScrapeData)
                  return (
                    <>
                      <div className="fb-block fb-block-user" dir="auto">
                        <span className="fb-block-label">Utilisateur</span>
                        <p className="fb-block-text">{user}</p>
                      </div>
                      <div className="fb-block fb-block-comment" dir="auto">
                        <span className="fb-block-label">Publication (extrait)</span>
                        <p className="fb-block-text">{comment}</p>
                      </div>
                    </>
                  )
                })()}
              </div>
              <div className="fb-scrape-actions-row">
                <button
                  type="button"
                  className="btn primary fb-scrape-action"
                  disabled={fbScrapeRowBusy === FB_POST_PREVIEW_ROW_KEY}
                  onClick={() => runIaOnPostPreview()}
                >
                  {fbScrapeRowBusy === FB_POST_PREVIEW_ROW_KEY ? 'IA + workflow…' : 'Catégoriser et traiter'}
                </button>
              </div>
              {fbScrapeRowResults[FB_POST_PREVIEW_ROW_KEY] ? (
                <div className="fb-scrape-result" role="status">
                  <p className="meta">
                    <strong>Catégorie :</strong> {fbScrapeRowResults[FB_POST_PREVIEW_ROW_KEY].category} ·{' '}
                    <strong>Urgence :</strong> {fbScrapeRowResults[FB_POST_PREVIEW_ROW_KEY].urgency} ·{' '}
                    <strong>Sentiment :</strong> {fbScrapeRowResults[FB_POST_PREVIEW_ROW_KEY].sentiment}
                  </p>
                  {fbScrapeRowResults[FB_POST_PREVIEW_ROW_KEY].workflow_logs?.length ? (
                    <>
                      <h4 className="fb-scrape-wf-title">Actions workflow</h4>
                      <ul className="actions">
                        {fbScrapeRowResults[FB_POST_PREVIEW_ROW_KEY].workflow_logs.map((log) => (
                          <li key={log.id}>
                            <span className="badge">{log.action_type}</span>
                            {log.detail}
                          </li>
                        ))}
                      </ul>
                      {fbDispatchableActionTypes(
                        fbScrapeRowResults[FB_POST_PREVIEW_ROW_KEY].workflow_logs,
                      ).length ? (
                        <div className="fb-scrape-dispatch">
                          <p className="fb-scrape-dispatch-hint">
                            Pour un envoi réel ou une relance, utilisez les champs ci-dessous.
                          </p>
                          {fbDispatchableActionTypes(
                            fbScrapeRowResults[FB_POST_PREVIEW_ROW_KEY].workflow_logs,
                          ).includes('email') ? (
                            <div className="fb-scrape-dispatch-block">
                              <label className="field fb-scrape-dispatch-field">
                                <span>Email destinataire (optionnel si SMTP_TO est défini dans .env)</span>
                                <input
                                  type="email"
                                  autoComplete="off"
                                  value={fbDispatchEmail[FB_POST_PREVIEW_ROW_KEY] ?? ''}
                                  onChange={(e) =>
                                    setFbDispatchEmail((prev) => ({
                                      ...prev,
                                      [FB_POST_PREVIEW_ROW_KEY]: e.target.value,
                                    }))
                                  }
                                  placeholder="client@exemple.com"
                                />
                              </label>
                              <button
                                type="button"
                                className="btn secondary fb-scrape-dispatch-btn"
                                disabled={fbDispatchBusy === `${FB_POST_PREVIEW_ROW_KEY}-email`}
                                onClick={() => runFbDispatch(FB_POST_PREVIEW_ROW_KEY, 'email')}
                              >
                                {fbDispatchBusy === `${FB_POST_PREVIEW_ROW_KEY}-email`
                                  ? 'Envoi e-mail…'
                                  : 'Envoyer / relancer l’e-mail'}
                              </button>
                            </div>
                          ) : null}
                          {fbDispatchableActionTypes(
                            fbScrapeRowResults[FB_POST_PREVIEW_ROW_KEY].workflow_logs,
                          ).includes('sms') ? (
                            <div className="fb-scrape-dispatch-block">
                              <label className="field fb-scrape-dispatch-field">
                                <span>Numéro mobile (optionnel si SMS_DEFAULT_TO est dans .env)</span>
                                <input
                                  type="tel"
                                  autoComplete="off"
                                  value={fbDispatchPhone[FB_POST_PREVIEW_ROW_KEY] ?? ''}
                                  onChange={(e) =>
                                    setFbDispatchPhone((prev) => ({
                                      ...prev,
                                      [FB_POST_PREVIEW_ROW_KEY]: e.target.value,
                                    }))
                                  }
                                  placeholder="+216…"
                                />
                              </label>
                              <button
                                type="button"
                                className="btn secondary fb-scrape-dispatch-btn"
                                disabled={fbDispatchBusy === `${FB_POST_PREVIEW_ROW_KEY}-sms`}
                                onClick={() => runFbDispatch(FB_POST_PREVIEW_ROW_KEY, 'sms')}
                              >
                                {fbDispatchBusy === `${FB_POST_PREVIEW_ROW_KEY}-sms`
                                  ? 'Envoi SMS…'
                                  : 'Envoyer / relancer le SMS'}
                              </button>
                            </div>
                          ) : null}
                        </div>
                      ) : null}
                    </>
                  ) : null}
                </div>
              ) : null}
            </div>
            {fbScrapeData.comments?.length ? (
              <ul className="fb-scrape-list">
                {fbScrapeData.comments.map((item, idx) => {
                  const row = scrapedCommentDisplay(item)
                  const rowRes = fbScrapeRowResults[idx]
                  const scrapeDispatchTypes = rowRes ? fbDispatchableActionTypes(rowRes.workflow_logs) : []
                  return (
                  <li
                    key={item.external_ref ? `${item.external_ref}-${idx}` : `fb-scrape-${idx}`}
                    className="fb-scrape-row"
                  >
                    <div className="fb-preview-dual fb-scrape-comment-dual">
                      <div className="fb-block fb-block-user" dir="auto">
                        <span className="fb-block-label">Utilisateur</span>
                        <p className="fb-block-text">{row.user}</p>
                      </div>
                      <div className="fb-block fb-block-comment" dir="auto">
                        <span className="fb-block-label">Commentaire</span>
                        <p className="fb-block-text">{row.body}</p>
                      </div>
                    </div>
                    <div className="fb-scrape-actions-row">
                      <button
                        type="button"
                        className="btn primary fb-scrape-action"
                        disabled={fbScrapeRowBusy === idx}
                        onClick={() => runIaOnScrapedComment(item, idx)}
                      >
                        {fbScrapeRowBusy === idx ? 'IA + workflow…' : 'Catégoriser et traiter'}
                      </button>
                    </div>
                    {rowRes ? (
                      <div className="fb-scrape-result" role="status">
                        <p className="meta">
                          <strong>Catégorie :</strong> {rowRes.category} · <strong>Urgence :</strong>{' '}
                          {rowRes.urgency} · <strong>Sentiment :</strong>{' '}
                          {rowRes.sentiment}
                        </p>
                        {rowRes.workflow_logs?.length ? (
                          <>
                            <h4 className="fb-scrape-wf-title">Actions workflow</h4>
                            <ul className="actions">
                              {rowRes.workflow_logs.map((log) => (
                                <li key={log.id}>
                                  <span className="badge">{log.action_type}</span>
                                  {log.detail}
                                </li>
                              ))}
                            </ul>
                            {scrapeDispatchTypes.length ? (
                              <div className="fb-scrape-dispatch">
                                <p className="fb-scrape-dispatch-hint">
                                  Le libellé « email » ci-dessus est informatif. Pour un envoi réel ou une relance,
                                  utilisez les champs et boutons ci-dessous (comme dans l’assistant bot).
                                </p>
                                {scrapeDispatchTypes.includes('email') ? (
                                  <div className="fb-scrape-dispatch-block">
                                    <label className="field fb-scrape-dispatch-field">
                                      <span>Email destinataire (optionnel si SMTP_TO est défini dans .env)</span>
                                      <input
                                        type="email"
                                        autoComplete="off"
                                        value={fbDispatchEmail[idx] ?? ''}
                                        onChange={(e) =>
                                          setFbDispatchEmail((prev) => ({ ...prev, [idx]: e.target.value }))
                                        }
                                        placeholder="client@exemple.com"
                                      />
                                    </label>
                                    <button
                                      type="button"
                                      className="btn secondary fb-scrape-dispatch-btn"
                                      disabled={fbDispatchBusy === `${idx}-email`}
                                      onClick={() => runFbDispatch(idx, 'email')}
                                    >
                                      {fbDispatchBusy === `${idx}-email`
                                        ? 'Envoi e-mail…'
                                        : 'Envoyer / relancer l’e-mail'}
                                    </button>
                                  </div>
                                ) : null}
                                {scrapeDispatchTypes.includes('sms') ? (
                                  <div className="fb-scrape-dispatch-block">
                                    <label className="field fb-scrape-dispatch-field">
                                      <span>Numéro mobile (optionnel si SMS_DEFAULT_TO est dans .env)</span>
                                      <input
                                        type="tel"
                                        autoComplete="off"
                                        value={fbDispatchPhone[idx] ?? ''}
                                        onChange={(e) =>
                                          setFbDispatchPhone((prev) => ({ ...prev, [idx]: e.target.value }))
                                        }
                                        placeholder="+216…"
                                      />
                                    </label>
                                    <button
                                      type="button"
                                      className="btn secondary fb-scrape-dispatch-btn"
                                      disabled={fbDispatchBusy === `${idx}-sms`}
                                      onClick={() => runFbDispatch(idx, 'sms')}
                                    >
                                      {fbDispatchBusy === `${idx}-sms` ? 'Envoi SMS…' : 'Envoyer / relancer le SMS'}
                                    </button>
                                  </div>
                                ) : null}
                              </div>
                            ) : null}
                          </>
                        ) : null}
                      </div>
                    ) : null}
                  </li>
                  )
                })}
              </ul>
            ) : (
              <p className="meta">Aucun bloc texte détecté après scroll — essaie une autre URL ou plus de contenu visible.</p>
            )}
          </>
        ) : null}
      </section>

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
        <h2>Facebook — API Meta (optionnel)</h2>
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
