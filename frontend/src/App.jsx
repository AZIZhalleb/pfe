import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import Lottie from 'lottie-react'
import AppNav, { SECTION_IDS } from './AppNav.jsx'
import AssistantChat from './AssistantChat.jsx'
import AuthScreen from './AuthScreen.jsx'
import DashboardCharts from './DashboardCharts.jsx'
import { authHeaders, clearSession, getStoredUser, getToken } from './auth.js'
import scrapeLoadingAnimation from './assets/scrape-loading.json'
import './App.css'

const API_BASE = import.meta.env.VITE_API_URL ?? 'http://127.0.0.1:18080'
const DEFAULT_FACEBOOK_WATCH_SOURCE = 'https://www.facebook.com/groups/191265956175341'

async function fetchJSON(path, options) {
  let res
  try {
    const { headers: optHeaders, ...rest } = options || {}
    res = await fetch(`${API_BASE}${path}`, {
      headers: authHeaders({ 'Content-Type': 'application/json', ...optHeaders }),
      ...rest,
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
    if (res.status === 401) {
      clearSession()
      const err = new Error('Session expirée. Reconnectez-vous.')
      err.code = 'UNAUTHORIZED'
      throw err
    }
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
    { method: 'POST', headers: authHeaders(), body: fd },
  )
  const text = await res.text()
  const data = text ? JSON.parse(text) : null
  if (!res.ok) {
    if (res.status === 401) {
      clearSession()
      const err = new Error('Session expirée. Reconnectez-vous.')
      err.code = 'UNAUTHORIZED'
      throw err
    }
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

/** Source enregistrée par l’API (openai, ollama, keywords…) — utile si Chrome et Cursor diffèrent. */
function categorizationSourceSuffix(row) {
  const s = row?.categorization_source
  if (!s) return null
  return (
    <>
      {' '}
      · <span className="cat-source">Moteur : {s}</span>
    </>
  )
}

/** Actions pour lesquelles l’UI peut proposer un bouton « relancer ». */
function fbDispatchableActionTypes(workflowLogs) {
  const out = new Set()
  for (const log of workflowLogs || []) {
    const t = String(log.action_type || '').toLowerCase()
    if (t === 'email' || t === 'sms' || t === 'promo') out.add(t)
  }
  return [...out]
}

const DISPATCH_SUCCESS_STATUSES = new Set([
  'simulated',
  'sent',
  'processed',
  'ok',
  'delivered',
])

function actionTypeLabelFr(actionType) {
  const t = String(actionType || '').toLowerCase()
  if (t === 'email') return 'E-mail'
  if (t === 'sms') return 'SMS'
  if (t === 'promo') return 'Code promo'
  if (t === 'none') return 'Aucune action requise'
  return actionType || 'Action'
}

/** Dernière action email/SMS/promo réellement exécutée (detail préfixé par [status]). */
function findDispatchedAction(workflowLogs) {
  const compact = compactWorkflowLogs(workflowLogs)
  for (let i = compact.length - 1; i >= 0; i -= 1) {
    const log = compact[i]
    const t = String(log?.action_type || '').toLowerCase()
    if (t !== 'email' && t !== 'sms' && t !== 'promo') continue
    const match = String(log?.detail || '').match(/^\[([^\]]+)\]/)
    if (!match) continue
    if (DISPATCH_SUCCESS_STATUSES.has(match[1].toLowerCase())) {
      return { action_type: t, status: match[1].toLowerCase() }
    }
  }
  return null
}

/**
 * Statut opérateur d’une ligne scrape :
 * - pending : scrapé seulement
 * - categorized : IA + workflow, action pas encore envoyée
 * - done : action envoyée, ou aucune action requise
 */
function scrapeTreatmentStatus(rowRes) {
  if (!rowRes) {
    return { key: 'pending', label: 'À traiter', detail: null }
  }
  const dispatched = findDispatchedAction(rowRes.workflow_logs)
  if (dispatched) {
    return {
      key: 'done',
      label: 'Traité',
      detail: `Action envoyée : ${actionTypeLabelFr(dispatched.action_type)}`,
    }
  }
  const dispatchable = fbDispatchableActionTypes(rowRes.workflow_logs)
  if (dispatchable.length === 0) {
    const compact = compactWorkflowLogs(rowRes.workflow_logs)
    const onlyNone =
      compact.length > 0 && compact.every((log) => String(log.action_type || '').toLowerCase() === 'none')
    if (onlyNone || compact.length === 0) {
      return {
        key: 'done',
        label: 'Traité',
        detail: 'Aucune action requise',
      }
    }
  }
  return {
    key: 'categorized',
    label: 'Catégorisé',
    detail: 'Choisissez et envoyez une action',
  }
}

function ScrapeTreatmentBadge({ status }) {
  if (!status) return null
  return (
    <span className={`fb-treat-badge fb-treat-badge--${status.key}`}>
      {status.key === 'done' ? <span className="fb-treat-badge-check" aria-hidden>✓</span> : null}
      {status.label}
    </span>
  )
}

/** Affichage compact: garde la dernière occurrence de chaque action. */
function compactWorkflowLogs(workflowLogs) {
  const logs = Array.isArray(workflowLogs) ? workflowLogs : []
  const seen = new Set()
  const out = []
  for (let i = logs.length - 1; i >= 0; i -= 1) {
    const log = logs[i]
    const t = String(log?.action_type || '').toLowerCase()
    if (!t || seen.has(t)) continue
    seen.add(t)
    out.push(log)
  }
  return out.reverse()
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

const FB_BADGE_WORDS = new Set([
  'fan',
  'fans',
  'rising',
  'top',
  'super',
  'loyal',
  'star',
  'badge',
  'contributor',
  'supporter',
  'ambassador',
])

const FB_BADGE_PHRASES = new Set([
  'rising fan',
  'top fan',
  'super fan',
  'loyal fan',
  'star fan',
  'fan de la page',
  'top contributor',
  'super supporter',
])

const LEADING_BODY_NOISE = new Set([
  'montant',
  'rising',
  'top',
  'super',
  'loyal',
  'fan',
  'fans',
  'badge',
  'contributor',
  'supporter',
  'verified',
  'vérifié',
  'verifie',
])

function isFbBadgeLabel(text) {
  if (text == null || !String(text).trim()) return false
  const t = String(text).trim().replace(/\s+/g, ' ').toLowerCase()
  if (FB_BADGE_PHRASES.has(t)) return true
  if (FB_BADGE_WORDS.has(t)) return true
  const words = t.split(' ')
  if (words.length === 2 && ['rising', 'top', 'super', 'loyal', 'star'].includes(words[0]) && ['fan', 'fans'].includes(words[1])) {
    return true
  }
  if (words.length <= 3 && words.every((w) => FB_BADGE_WORDS.has(w) || ['de', 'la', 'le', 'page'].includes(w))) {
    return true
  }
  return false
}

function stripLeadingBodyNoiseWords(words) {
  const w = [...words]
  while (w.length && LEADING_BODY_NOISE.has(w[0].toLowerCase())) w.shift()
  while (w.length >= 2 && isFbBadgeLabel(`${w[0]} ${w[1]}`)) w.splice(0, 2)
  while (w.length && isFbBadgeLabel(w[0])) w.shift()
  return w
}

const COMMENT_START_WORDS = new Set([
  'merci',
  'bonjour',
  'bonsoir',
  'salut',
  'slm',
  'slt',
  'cc',
  'bjr',
  'please',
  'svp',
  'stp',
  'blhi',
  'belhi',
  'kifech',
  'kifach',
  'kifash',
  'chno',
  'aide',
  'help',
  'pourquoi',
  'problem',
  'probleme',
  'souci',
  'plainte',
])

function tokenIsLatinDisplayNamePart(w) {
  const t = (w || '').trim()
  if (t.length < 2 || t.length > 48) return false
  const low = t.toLowerCase()
  if (COMMENT_START_WORDS.has(low) || FB_BADGE_WORDS.has(low)) return false
  const { lat, ar } = scriptLetterCounts(t)
  if (ar > 0 && lat === 0) return false
  if (ar > lat) return false
  if (!/[A-Za-z\u0600-\u06FF]/.test(t)) return false
  // Arabizi (N7eb, 3lech, 5g) appartient au commentaire, pas au nom Facebook.
  if (/\d/.test(t)) return false
  if (t[0] === t[0].toLowerCase() && t[0] !== t[0].toUpperCase()) return false
  return t[0] === t[0].toUpperCase()
}

function guessAuthorPrefixLen(words) {
  if (!words.length) return 0
  let n = 0
  for (let i = 0; i < words.length && i < 3; i += 1) {
    if (tokenIsLatinDisplayNamePart(words[i])) n = i + 1
    else break
  }
  if (n === 0) return 0
  // « Lass Sassi Lass » : le 3ᵉ token répète le préfixe → Prénom + Nom.
  if (n >= 3) {
    const a = words[0].toLowerCase()
    const b = words[1].toLowerCase()
    if (words[2].toLowerCase() === a || words[2].toLowerCase() === b) n = 2
  }
  if (n >= words.length) return Math.min(words.length, n === 2 ? 2 : 3)
  return n
}

function collapseRepeatedAuthorTokens(words) {
  if (words.length < 3) return null
  for (const nameLen of [2, 1]) {
    if (words.length < nameLen + 1) continue
    const name = words.slice(0, nameLen)
    const nameCf = name.map((w) => w.toLowerCase())
    if (
      words.length >= 2 * nameLen &&
      words
        .slice(nameLen, 2 * nameLen)
        .map((w) => w.toLowerCase())
        .every((w, i) => w === nameCf[i])
    ) {
      return { author: name, body: words.slice(2 * nameLen) }
    }
    if (nameCf.includes(words[nameLen].toLowerCase())) {
      let i = nameLen
      while (i < words.length && nameCf.includes(words[i].toLowerCase())) i += 1
      if (i > nameLen) return { author: name, body: words.slice(i) }
    }
  }
  return null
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
  let words = trimTrailingMetaTokens(cleaned.split(' ').filter(Boolean))
  words = stripLeadingBodyNoiseWords(words)
  const full = cleaned
  if (!words.length) return { author: null, body: null }

  const collapsed = collapseRepeatedAuthorTokens(words)
  if (collapsed) {
    return {
      author: collapsed.author.join(' ') || null,
      body: collapsed.body.join(' ') || null,
    }
  }

  const nName = guessAuthorPrefixLen(words)
  if (nName > 0 && nName < words.length) {
    return {
      author: words.slice(0, nName).join(' '),
      body: words.slice(nName).join(' ') || null,
    }
  }
  if (nName > 0 && nName === words.length) {
    return { author: words.join(' '), body: null }
  }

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

function refineScrapedAuthorBody(author, body, raw) {
  let a = author != null && String(author).trim() ? String(author).trim() : null
  let b = body != null && String(body).trim() ? String(body).trim() : null
  if (a && isFbBadgeLabel(a)) a = null

  if (!a && (b || (raw && String(raw).trim()))) {
    let cleaned = stripFbTrailingChrome((b || raw || '').trim())
    cleaned = cleaned.replace(/\s+\d{1,6}$/, '').trim().replace(/\s+/g, ' ')
    let words = stripLeadingBodyNoiseWords(trimTrailingMetaTokens(cleaned.split(' ').filter(Boolean)))
    const n = guessAuthorPrefixLen(words)
    if (n > 0 && n < words.length) {
      a = words.slice(0, n).join(' ')
      b = words.slice(n).join(' ') || null
    } else if (!b && raw) {
      const collapsed = splitSeleniumLineFallback(raw)
      if (collapsed.author && !isFbBadgeLabel(collapsed.author)) {
        a = collapsed.author
        b = collapsed.body
      }
    }
  }

  if (a && b) {
    if (b.startsWith(a)) b = b.slice(a.length).trim().replace(/\s+/g, ' ')
    b = stripLeadingBodyNoiseWords(b.split(' ')).join(' ')
    if (b.startsWith(a)) b = b.slice(a.length).trim().replace(/\s+/g, ' ')
  }
  if (a && isFbBadgeLabel(a)) a = null
  return { author: a, body: b }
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
  const isHiddenAuthor = (name) => {
    const n = (name || '')
      .normalize('NFD')
      .replace(/[\u0300-\u036f]/g, '')
      .trim()
      .toLowerCase()
    return n === 'auteur orange'
  }

  const fb = splitSeleniumLineFallback(item.text)
  let user = (item.display_author ?? fb.author)?.trim() || null
  let body = (item.display_body ?? fb.body ?? item.text)?.trim() || null
  const refined = refineScrapedAuthorBody(user, body, item.text)
  const cleanUser = refined.author?.trim() || '—'
  const hideRow = cleanUser !== '—' && isHiddenAuthor(cleanUser)
  return {
    user: cleanUser,
    showUser: cleanUser !== '—' && !isHiddenAuthor(cleanUser),
    hideRow,
    body: refined.body?.trim() || '—',
  }
}

function messengerUrlFromFacebookProfile(profileUrl) {
  if (!profileUrl) return null
  try {
    const profile = new URL(profileUrl)
    const profileId =
      profile.pathname.toLowerCase() === '/profile.php'
        ? profile.searchParams.get('id')
        : profile.pathname.replace(/^\/|\/$/g, '')
    if (!profileId || profileId.includes('/')) return null
    return `https://www.facebook.com/messages/t/${encodeURIComponent(profileId)}`
  } catch {
    return null
  }
}

function cleanWatchDisplayText(value) {
  const lines = String(value || '')
    .split('\n')
    .map((line) => line.trim().replace(/\*\*/g, '').replace(/\s*…\s*See more\s*$/i, ''))
  return lines
    .filter((line, index) => {
      const isGroupMemberSuggestion = /^(?:and\s+)?\d+\s+(?:friends|amis)\s+are\s+members\.?$/i.test(line)
      const nextIsGroupMemberSuggestion = /^(?:and\s+)?\d+\s+(?:friends|amis)\s+are\s+members\.?$/i.test(
        lines[index + 1] || '',
      )
      return (
        line.length > 2 &&
        !/^(comment as|reply|share|add friend)\b/i.test(line) &&
        !/^\d+$/.test(line) &&
        !isGroupMemberSuggestion &&
        !nextIsGroupMemberSuggestion &&
        !/^(?:\d+\s+)?followers?$/i.test(line) &&
        !/^\d+\s+mutual friends?$/i.test(line)
      )
    })
    .join('\n')
    .trim()
}

const DASHBOARD_LABELS = {
  category: {
    paiement: 'Paiement',
    logistique: 'Logistique',
    produit_technique: 'Produit / technique',
    relation_client: 'Relation client',
    autre: 'Autre',
    '—': 'Non classé',
  },
  urgency: {
    basse: 'Basse',
    moyenne: 'Moyenne',
    haute: 'Haute',
    '—': 'Non classé',
  },
  sentiment: {
    positif: 'Positif',
    'négatif': 'Négatif',
    negatif: 'Négatif',
    negative: 'Négatif',
    neutre: 'Neutre',
    '—': 'Non classé',
  },
  source: {
    facebook_scrape: 'Facebook (scrape)',
    facebook_selenium: 'Facebook (Selenium)',
    facebook: 'Facebook (API)',
    formulaire: 'Formulaire',
    csv: 'Import CSV',
    bot_assistant: 'Assistant bot',
    bot_preview: 'Aperçu bot',
    '—': 'Autre',
  },
}

function dashboardLabel(kind, key) {
  return DASHBOARD_LABELS[kind]?.[key] ?? key.replace(/_/g, ' ')
}

const STAT_FIELD_BY_KIND = {
  category: 'category',
  urgency: 'urgency',
  sentiment: 'sentiment',
  source: 'source',
}

function isNegativeSentiment(value) {
  const s = (value || '').trim().toLowerCase()
  return s === 'négatif' || s === 'negatif' || s === 'negative'
}

function feedbackMatchesFilter(feedback, filter) {
  if (!filter) return true
  const { field, value } = filter
  if (field === 'created_at' && value === '__last_7_days__') {
    if (!feedback.created_at) return false
    const created = new Date(feedback.created_at)
    const limit = new Date()
    limit.setDate(limit.getDate() - 7)
    return created >= limit
  }
  if (field === 'sentiment' && value === '__negative__') {
    return isNegativeSentiment(feedback.sentiment)
  }
  const actual = feedback[field] ?? '—'
  return actual === value
}

function StatBlock({ title, mapObj, labelKind, grandTotal, onItemClick }) {
  const entries = Object.entries(mapObj || {}).sort((a, b) => b[1] - a[1])
  if (entries.length === 0) return null
  const base = grandTotal > 0 ? grandTotal : entries.reduce((sum, [, v]) => sum + v, 0)
  return (
    <div className="stat-block">
      <h4>{title}</h4>
      <ul className="stat-list">
        {entries.map(([k, v]) => {
          const pct = base > 0 ? Math.round((v / base) * 100) : 0
          const label = dashboardLabel(labelKind, k)
          return (
          <li key={k}>
              <button
                type="button"
                className="stat-list-btn"
                title={`Voir dans l’historique : ${label}`}
                onClick={() => onItemClick?.(k, label)}
              >
                <div className="stat-row-head">
                  <span className="stat-row-label">{label}</span>
                  <span className="stat-row-value">
                    <strong>{v}</strong>
                    <span className="stat-row-pct">{pct}%</span>
                  </span>
                </div>
                <div className="stat-bar-track" aria-hidden>
                  <div className="stat-bar-fill" style={{ width: `${pct}%` }} />
                </div>
              </button>
          </li>
          )
        })}
      </ul>
    </div>
  )
}

function DashboardKpi({ label, value, accent, onClick, hint, hintValue }) {
  const clickable = typeof onClick === 'function' && value > 0
  return (
    <div
      className={`kpi-card${accent ? ' kpi-card--accent' : ''}${clickable ? ' kpi-card--clickable' : ''}`}
      role={clickable ? 'button' : undefined}
      tabIndex={clickable ? 0 : undefined}
      title={clickable ? hint || `Voir dans l’historique : ${label}` : undefined}
      onClick={clickable ? onClick : undefined}
      onKeyDown={
        clickable
          ? (e) => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault()
                onClick()
              }
            }
          : undefined
      }
    >
      <span className="kpi-label">{label}</span>
      <span className="kpi-value">{value}</span>
      {hintValue ? <span className="kpi-hint">{hintValue}</span> : null}
    </div>
  )
}

export default function App() {
  const [user, setUser] = useState(() => (getToken() ? getStoredUser() : null))
  const [authChecking, setAuthChecking] = useState(() => Boolean(getToken()))
  const [items, setItems] = useState([])
  const [stats, setStats] = useState(null)
  const [source, setSource] = useState('formulaire')
  const [customerEmail, setCustomerEmail] = useState('')
  const [customerPhone, setCustomerPhone] = useState('')
  const [rawText, setRawText] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)
  const [toasts, setToasts] = useState([])
  const toastTimersRef = useRef(new Map())
  const [lastResult, setLastResult] = useState(null)
  const [fbWatchUrl, setFbWatchUrl] = useState(DEFAULT_FACEBOOK_WATCH_SOURCE)
  const [fbWatchLoading, setFbWatchLoading] = useState(false)
  const [fbWatchData, setFbWatchData] = useState(null)
  const [fbWatchAlerts, setFbWatchAlerts] = useState([])
  const [fbWatchAlertsExpanded, setFbWatchAlertsExpanded] = useState(true)
  const [fbScrapeUrl, setFbScrapeUrl] = useState('')
  const [fbScrapeLoading, setFbScrapeLoading] = useState(false)
  const [fbScrapeElapsedSec, setFbScrapeElapsedSec] = useState(0)
  const [fbScrapeData, setFbScrapeData] = useState(null)
  const [fbScrapeMode, setFbScrapeMode] = useState('comments')
  const [fbScrapeRowBusy, setFbScrapeRowBusy] = useState(null)
  const [fbScrapeRowResults, setFbScrapeRowResults] = useState({})
  const [fbScrapeStatusFilter, setFbScrapeStatusFilter] = useState(null)
  const [fbWatchProcessLoading, setFbWatchProcessLoading] = useState(null)
  const [fbDispatchEmail, setFbDispatchEmail] = useState({})
  const [fbDispatchPromoEmail, setFbDispatchPromoEmail] = useState({})
  const [fbDispatchPhone, setFbDispatchPhone] = useState({})
  const [fbDispatchPanelAction, setFbDispatchPanelAction] = useState({})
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
  const [menuOpen, setMenuOpen] = useState(false)
  const [historySelected, setHistorySelected] = useState(() => new Set())
  const [historyFilter, setHistoryFilter] = useState(null)
  const [historyPageOpen, setHistoryPageOpen] = useState(true)
  const [historyExpanded, setHistoryExpanded] = useState(true)
  const [historyDeleteBusy, setHistoryDeleteBusy] = useState(false)
  const [detailOpen, setDetailOpen] = useState(false)
  const [detail, setDetail] = useState(null)
  const [detailLoading, setDetailLoading] = useState(false)

  function dismissToast(id) {
    setToasts((prev) => prev.filter((t) => t.id !== id))
    const timer = toastTimersRef.current.get(id)
    if (timer) {
      window.clearTimeout(timer)
      toastTimersRef.current.delete(id)
    }
  }

  function showToast(message, { tone = 'success', durationMs = 4500 } = {}) {
    const id = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
    setToasts((prev) => [...prev.slice(-3), { id, message, tone }])
    const timer = window.setTimeout(() => dismissToast(id), durationMs)
    toastTimersRef.current.set(id, timer)
  }

  useEffect(() => {
    const timers = toastTimersRef.current
    return () => {
      for (const timer of timers.values()) window.clearTimeout(timer)
      timers.clear()
    }
  }, [])

  const load = useCallback(async () => {
    setError(null)
    try {
      const [listData, statsData] = await Promise.all([
        fetchJSON('/feedbacks?limit=200'),
        fetchJSON('/feedbacks/stats/summary'),
      ])
      setItems(listData)
      setStats(statsData)
    } catch (err) {
      if (err.code === 'UNAUTHORIZED') {
        setUser(null)
        return
      }
      throw err
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    async function verifySession() {
      if (!getToken()) {
        setAuthChecking(false)
        return
      }
      try {
        const me = await fetchJSON('/auth/me')
        if (!cancelled) setUser(me)
      } catch {
        clearSession()
        if (!cancelled) setUser(null)
      } finally {
        if (!cancelled) setAuthChecking(false)
      }
    }
    verifySession()
    return () => {
      cancelled = true
    }
  }, [])

  function handleLogout() {
    clearSession()
    setUser(null)
    setItems([])
    setStats(null)
    setMenuOpen(false)
  }
  useEffect(() => {
    if (!user) return
    load().catch((e) => {
      if (e.code === 'UNAUTHORIZED') setUser(null)
      else setError(e.message)
    })
  }, [load, user])

  useEffect(() => {
    if (!user) return
    fetchJSON(`/collect/facebook/watch-alerts?source_url=${encodeURIComponent(DEFAULT_FACEBOOK_WATCH_SOURCE)}`)
      .then((alerts) => setFbWatchAlerts(alerts))
      .catch(() => {})
  }, [user])

  useEffect(() => {
    if (botPreview && botResultRef.current) {
      botResultRef.current.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
    }
  }, [botPreview])

  useEffect(() => {
    const history = document.getElementById(SECTION_IDS.history)
    const csv = document.getElementById(SECTION_IDS.csv)
    if (history && csv && csv.nextElementSibling !== history) csv.after(history)
  })

  const filteredHistoryItems = useMemo(
    () => items.filter((f) => feedbackMatchesFilter(f, historyFilter)),
    [items, historyFilter],
  )

  function goToHistoryFilter(field, value, label) {
    setHistoryFilter({ field, value, label })
    setHistorySelected(new Set())
    const el = document.getElementById(SECTION_IDS.history)
    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }

  function clearHistoryFilter() {
    setHistoryFilter(null)
    setHistorySelected(new Set())
    const el = document.getElementById(SECTION_IDS.history)
    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }

  function statBlockFilterHandler(labelKind) {
    const field = STAT_FIELD_BY_KIND[labelKind]
    return (key, label) => goToHistoryFilter(field, key, label)
  }

  function applyUrgencyQuickFilter(level) {
    if (!level) {
      clearHistoryFilter()
      return
    }
    const label = `Urgence ${dashboardLabel('urgency', level)}`
    goToHistoryFilter('urgency', level, label)
  }

  function isUrgencyQuickActive(level) {
    return historyFilter?.field === 'urgency' && historyFilter?.value === level
  }

  function toggleHistorySelect(id) {
    setHistorySelected((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  const allFilteredHistorySelected =
    filteredHistoryItems.length > 0 &&
    filteredHistoryItems.every((f) => historySelected.has(f.id))

  function toggleSelectAllHistory() {
    if (allFilteredHistorySelected) {
      setHistorySelected(new Set())
      return
    }
    setHistorySelected(new Set(filteredHistoryItems.map((f) => f.id)))
  }

  async function deleteSelectedHistory() {
    const ids = [...historySelected]
    if (ids.length === 0) return
    if (!window.confirm(`Supprimer ${ids.length} retour(s) sélectionné(s) ?`)) return
    setHistoryDeleteBusy(true)
    setError(null)
    try {
      await fetchJSON('/feedbacks/bulk-delete', {
        method: 'POST',
        body: JSON.stringify({ ids }),
      })
      if (detail?.id && ids.includes(detail.id)) {
        setDetailOpen(false)
        setDetail(null)
      }
      setHistorySelected(new Set())
      await load()
      showToast(
        ids.length > 1
          ? `${ids.length} retours supprimés.`
          : 'Retour supprimé.',
      )
    } catch (err) {
      setError(err.message)
    } finally {
      setHistoryDeleteBusy(false)
    }
  }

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

  function normalizedFacebookUrl(value) {
    let url = (value || '').trim().replace(/[\u200b-\u200d\ufeff\u00a0]/g, '')
    if (url && !/^https?:\/\//i.test(url) && /facebook\.com|fb\.com|fb\.watch/i.test(url)) {
      url = `https://${url.replace(/^\/+/, '')}`
    }
    return url
  }

  async function runFacebookScrape(urlOverride = fbScrapeUrl, mode = 'comments') {
    const postUrl = normalizedFacebookUrl(urlOverride)
    setFbScrapeLoading(true)
    setFbScrapeElapsedSec(0)
    setError(null)
    setFbScrapeData(null)
    setFbScrapeMode(mode)
    setFbScrapeRowResults({})
    setFbScrapeStatusFilter(null)
    setFbDispatchEmail({})
    setFbDispatchPromoEmail({})
    setFbDispatchPhone({})
    setFbDispatchPanelAction({})
    setFbDispatchBusy(null)
    const startedAt = Date.now()
    const tick = window.setInterval(() => {
      setFbScrapeElapsedSec(Math.floor((Date.now() - startedAt) / 1000))
    }, 250)
    try {
      const payload = postUrl ? { post_url: postUrl, post_only: mode === 'post' } : {}
      const data = await fetchJSON('/collect/facebook/selenium-scrape', {
        method: 'POST',
        body: JSON.stringify(payload),
      })
      setFbScrapeData(data)
      const n = data?.comments_total ?? (Array.isArray(data?.comments) ? data.comments.length : 0)
      if (mode === 'post') {
        showToast('Scraping terminé — publication extraite.')
      } else {
        showToast(
          n > 0
            ? `Scraping terminé — ${n} commentaire${n > 1 ? 's' : ''} trouvé${n > 1 ? 's' : ''}.`
            : 'Scraping terminé.',
        )
      }
      return data
    } catch (err) {
      setError(err.message)
    } finally {
      window.clearInterval(tick)
      setFbScrapeLoading(false)
    }
  }

  async function scanFacebookWatchSource() {
    const sourceUrl = normalizedFacebookUrl(fbWatchUrl)
    if (!sourceUrl) {
      setError('Saisissez l’URL de la Page ou du groupe Facebook.')
      return
    }
    setFbWatchLoading(true)
    setError(null)
    setFbWatchData(null)
    try {
      const started = await fetchJSON('/collect/facebook/watch-posts/start', {
        method: 'POST',
        body: JSON.stringify({ source_url: sourceUrl, keywords: ['Orange Tunisie', 'OrangeTN', 'Orange'] }),
      })
      const jobId = started.job_id
      for (;;) {
        await new Promise((resolve) => setTimeout(resolve, 2000))
        const job = await fetchJSON(`/collect/facebook/watch-posts/jobs/${jobId}`)
        if (job.status === 'running') continue
        if (job.status === 'error') {
          throw new Error(job.message || 'Échec de la vérification Facebook.')
        }
        const data = job.result
        setFbWatchData(data)
        setFbWatchAlerts(data?.active_alerts ?? [])
        const alertCount = (data?.active_alerts ?? []).length
        showToast(
          alertCount > 0
            ? `Vérification terminée — ${alertCount} alerte${alertCount > 1 ? 's' : ''}.`
            : 'Vérification terminée — aucune nouvelle alerte.',
        )
        break
      }
    } catch (err) {
      setError(err.message)
      try {
        const alerts = await fetchJSON(
          `/collect/facebook/watch-alerts?source_url=${encodeURIComponent(sourceUrl)}`,
        )
        setFbWatchAlerts(alerts)
      } catch {
        /* ignore reload failure */
      }
    } finally {
      setFbWatchLoading(false)
    }
  }

  async function scrapeWatchedPost(postUrl) {
    if (fbScrapeLoading || fbWatchProcessLoading) return
    setFbScrapeUrl(postUrl)
    setFbWatchAlertsExpanded(false)
    // Attendre le rendu du repli : sinon la position calculée avant que les
    // alertes disparaissent fait défiler trop bas, jusque dans l'historique.
    requestAnimationFrame(() => {
      const scrapeSection = document.getElementById(SECTION_IDS.scrape)
      if (scrapeSection) scrapeSection.scrollIntoView({ behavior: 'smooth', block: 'start' })
    })
    setFbWatchProcessLoading(postUrl)
    try {
      const data = await runFacebookScrape(postUrl, 'post')
      if (!data || buildPostPreviewParts(data).comment === '—') {
        throw new Error("Le texte de la publication n’a pas pu être extrait.")
      }
    } catch (err) {
      setError(err.message)
    } finally {
      setFbWatchProcessLoading(null)
    }
  }

  async function deleteWatchedAlert(alert) {
    if (!window.confirm('Supprimer cette alerte Facebook ?')) return
    try {
      await fetchJSON(`/collect/facebook/watch-alerts/${alert.id}`, { method: 'DELETE' })
      setFbWatchAlerts((alerts) => alerts.filter((item) => item.id !== alert.id))
    } catch (err) {
      setError(err.message)
    }
  }

  async function runIaOnPostPreview() {
    if (!fbScrapeData) return
    const { comment } = buildPostPreviewParts(fbScrapeData)
    if (!comment || comment === '—') return
    setFbScrapeRowBusy(FB_POST_PREVIEW_ROW_KEY)
    setError(null)
    try {
      const ext = `fb_sel_post:${await sha256HexPrefix(`${comment}|${fbScrapeUrl || ''}`, 40)}`
      const created = await fetchJSON('/feedbacks', {
        method: 'POST',
        body: JSON.stringify({
          source: 'facebook_post',
          raw_text: comment,
          external_ref: ext,
        }),
      })
      setFbScrapeRowResults((prev) => ({ ...prev, [FB_POST_PREVIEW_ROW_KEY]: created }))
      await load()
      const status = scrapeTreatmentStatus(created)
      if (status.key === 'done') {
        showToast('Publication traitée — aucune action requise.')
      } else {
        showToast('Publication catégorisée — choisissez une action.')
      }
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
      const status = scrapeTreatmentStatus(created)
      if (status.key === 'done') {
        showToast('Commentaire traité — aucune action requise.')
      } else {
        showToast('Commentaire catégorisé — choisissez une action.')
      }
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
      if (actionType === 'promo') {
        const v = fbDispatchPromoEmail[rowIdx]
        if (v != null && String(v).trim() !== '') payload.customer_email = String(v).trim()
      }
      await fetchJSON(`/feedbacks/${r.id}/dispatch-action`, {
        method: 'POST',
        body: JSON.stringify(payload),
      })
      const full = await fetchJSON(`/feedbacks/${r.id}`)
      setFbScrapeRowResults((prev) => ({ ...prev, [rowIdx]: full }))
      await load()
      showToast(`Commentaire traité — ${actionTypeLabelFr(actionType)} envoyé.`)
    } catch (err) {
      setError(err.message)
    } finally {
      setFbDispatchBusy(null)
    }
  }

  async function runDetailDispatch(actionType) {
    if (!detail?.id) return
    const id = detail.id
    setFbDispatchBusy(`detail-${actionType}`)
    try {
      const payload = { action_type: actionType }
      if (actionType === 'sms') payload.customer_phone = fbDispatchPhone[id] ?? ''
      if (actionType === 'email') payload.customer_email = fbDispatchEmail[id] ?? ''
      if (actionType === 'promo') payload.customer_email = fbDispatchPromoEmail[id] ?? ''
      await fetchJSON(`/feedbacks/${id}/dispatch-action`, {
        method: 'POST',
        body: JSON.stringify(payload),
      })
      setDetail(await fetchJSON(`/feedbacks/${id}`))
      await load()
    } catch (err) {
      setError(err.message)
    } finally {
      setFbDispatchBusy(null)
    }
  }

  if (authChecking) {
    return (
      <div className="auth-page">
        <p className="auth-checking">Vérification de la session…</p>
      </div>
    )
  }

  if (!user) {
    return <AuthScreen onAuthenticated={setUser} />
  }

  return (
    <div className="app">
      <AppNav
        open={menuOpen}
        onClose={() => setMenuOpen(false)}
        onNavigate={(sectionId) => {
          setHistoryPageOpen(sectionId === SECTION_IDS.history)
          if (sectionId === SECTION_IDS.history) {
            requestAnimationFrame(() =>
              document.getElementById(SECTION_IDS.history)?.scrollIntoView({ behavior: 'smooth', block: 'start' }),
            )
          }
        }}
      />
      <header className="header">
        <button
          type="button"
          className="menu-toggle"
          aria-expanded={menuOpen}
          aria-controls="app-navigation"
          onClick={() => setMenuOpen(true)}
        >
          <span className="menu-toggle-icon" aria-hidden />
          Menu
        </button>
        <img src="/orange-logo.png" alt="Orange" className="header-logo" width={48} height={48} />
        <div className="header-text">
        <h1>Retours clients</h1>
          <p className="header-subtitle">Automatisation des feedbacks — Orange Tunisie</p>
        </div>
        <div className="header-user">
          <div className="header-user-meta">
            <strong>{user.full_name}</strong>
            <span>{user.matricule}</span>
          </div>
          <button type="button" className="btn ghost header-logout" onClick={handleLogout}>
            Déconnexion
          </button>
        </div>
      </header>

      <div className="toast-stack" aria-live="polite" aria-relevant="additions">
        {toasts.map((toast) => (
          <div
            key={toast.id}
            className={`toast toast--${toast.tone}`}
            role="status"
          >
            <p className="toast-message">{toast.message}</p>
            <button
              type="button"
              className="toast-dismiss"
              aria-label="Fermer la notification"
              onClick={() => dismissToast(toast.id)}
            >
              ×
            </button>
          </div>
        ))}
      </div>

      {error ? (
        <div className="banner-error" role="alert">
          <p className="msg error banner-error-text">{error}</p>
          <button type="button" className="btn ghost banner-error-dismiss" onClick={() => setError(null)}>
            Fermer
          </button>
        </div>
      ) : null}

      {stats ? (
        <section id={SECTION_IDS.dashboard} className="panel stats-panel app-section">
          <div className="dash-hero">
            <div>
              <h2>Tableau de bord</h2>
              <p className="dash-hero-sub">Vue d’ensemble des retours clients Orange Tunisie</p>
            </div>
            <div className="dash-hero-badges">
              <span className="dash-badge">{stats.total} retours</span>
              <span className="dash-badge dash-badge--warn">{stats.high_urgency ?? 0} urgences</span>
            </div>
          </div>
          <div className="kpi-grid">
            <DashboardKpi
              label="Total retours"
              value={stats.total}
              accent
              onClick={() => clearHistoryFilter()}
              hint="Afficher tous les retours dans l’historique"
              hintValue="Tous canaux"
            />
            <DashboardKpi
              label="Urgence haute"
              value={stats.high_urgency ?? 0}
              onClick={() => goToHistoryFilter('urgency', 'haute', 'Urgence haute')}
              hintValue={
                stats.total > 0
                  ? `${Math.round(((stats.high_urgency ?? 0) / stats.total) * 100)}% du total`
                  : '0%'
              }
            />
            <DashboardKpi
              label="Sentiment négatif"
              value={stats.negative_sentiment ?? 0}
              onClick={() => goToHistoryFilter('sentiment', '__negative__', 'Sentiment négatif')}
              hintValue={
                stats.total > 0
                  ? `${Math.round(((stats.negative_sentiment ?? 0) / stats.total) * 100)}% du total`
                  : '0%'
              }
            />
            <DashboardKpi
              label="7 derniers jours"
              value={stats.last_7_days ?? 0}
              onClick={() => goToHistoryFilter('created_at', '__last_7_days__', '7 derniers jours')}
              hintValue="Activité récente"
            />
          </div>

          <DashboardCharts stats={stats} />

          <h3 className="dash-section-title">Détail des répartitions</h3>
          <div className="stat-grid">
            <StatBlock
              title="Par catégorie"
              mapObj={stats.by_category}
              labelKind="category"
              grandTotal={stats.total}
              onItemClick={statBlockFilterHandler('category')}
            />
            <StatBlock
              title="Par urgence"
              mapObj={stats.by_urgency}
              labelKind="urgency"
              grandTotal={stats.total}
              onItemClick={statBlockFilterHandler('urgency')}
            />
            <StatBlock
              title="Par sentiment"
              mapObj={stats.by_sentiment}
              labelKind="sentiment"
              grandTotal={stats.total}
              onItemClick={statBlockFilterHandler('sentiment')}
            />
            {Object.keys(stats.by_source || {}).length > 0 ? (
              <StatBlock
                title="Par source"
                mapObj={stats.by_source}
                labelKind="source"
                grandTotal={stats.total}
                onItemClick={statBlockFilterHandler('source')}
              />
            ) : null}
          </div>
        </section>
      ) : null}

      <section id={SECTION_IDS.watch} className="panel fb-watch-panel app-section">
        <h2>Veille Facebook</h2>
        <p className="meta">
          Vérifiez les publications récentes d’une Page ou d’un groupe, puis détectez les posts qui mentionnent Orange.
        </p>
        <label className="field">
          <span>URL de la Page ou du groupe Facebook</span>
          <input
            type="url"
            value={fbWatchUrl}
            onChange={(e) => setFbWatchUrl(e.target.value)}
            placeholder="https://www.facebook.com/…"
            autoComplete="off"
          />
        </label>
        <button
          type="button"
          className={`btn primary${fbWatchLoading ? ' is-loading' : ''}`}
          disabled={fbWatchLoading}
          onClick={scanFacebookWatchSource}
        >
          {fbWatchLoading ? (
            <span className="btn-loading-content">
              <span className="btn-loading-lottie" aria-hidden>
                <Lottie animationData={scrapeLoadingAnimation} loop autoplay />
              </span>
              Vérification en cours…
            </span>
          ) : (
            'Vérifier les nouveaux posts'
          )}
        </button>
        {fbWatchLoading ? (
          <p className="meta">Scan Facebook en arrière-plan (environ 1 à 2 minutes). L’interface reste utilisable.</p>
        ) : null}

        {fbWatchData ? (
          <div className="fb-watch-results" role="status">
            <p className="meta">
              <strong>{fbWatchData.checked_posts ?? 0}</strong> post(s) vérifié(s) ·{' '}
              <strong>{fbWatchData.matches?.length ?? 0}</strong> mentionnant Orange détecté(s).
            </p>
            {fbWatchData.new_alerts ? (
              <p className="meta fb-watch-new-alerts">{fbWatchData.new_alerts} nouvelle(s) alerte(s) enregistrée(s).</p>
            ) : (
              <p className="meta">Aucun nouveau post : les alertes existantes ont été mises à jour si besoin.</p>
            )}
          </div>
        ) : null}
        {fbWatchAlerts.length ? (
          <div className="fb-watch-alert-history">
            <button
              type="button"
              className="fb-watch-history-toggle"
              onClick={() => setFbWatchAlertsExpanded((expanded) => !expanded)}
              aria-expanded={fbWatchAlertsExpanded}
            >
              <span>Alertes conservées 30 jours</span>
              <span className={`fb-watch-history-arrow${fbWatchAlertsExpanded ? ' is-expanded' : ''}`} aria-hidden="true">⌄</span>
            </button>
            {fbWatchAlertsExpanded ? <ul className="fb-watch-list">
              {fbWatchAlerts.map((alert) => {
                const isNew =
                  fbWatchData?.matches?.some((post) => post.post_url === alert.post_url) &&
                  Math.abs(new Date(alert.first_seen_at).getTime() - new Date(alert.last_seen_at).getTime()) < 5000
                return (
                <li key={alert.id} className="fb-watch-item">
                  <div className="fb-watch-content" dir="auto">
                    <div className="fb-watch-card-head">
                      <span className={`fb-watch-status${isNew ? '' : ' fb-watch-status--saved'}`}>
                        {isNew ? 'Nouvelle détection' : 'Alerte enregistrée'}
                      </span>
                      <span className="fb-watch-keyword-badge">{alert.matched_keywords?.join(' · ')}</span>
                    </div>
                    <p className="fb-watch-text">{cleanWatchDisplayText(alert.text)}</p>
                    <span className="fb-watch-keywords">
                      Détecté le {new Date(alert.first_seen_at).toLocaleString('fr-FR')}
                    </span>
                  </div>
                  <aside className="fb-watch-actions">
                    <a href={alert.post_url} target="_blank" rel="noreferrer" className="btn fb-watch-open-results">
                      Ouvrir le post ↗
                    </a>
                    <button
                      type="button"
                      className="btn secondary"
                      disabled={fbScrapeLoading || Boolean(fbWatchProcessLoading)}
                      onClick={() => scrapeWatchedPost(alert.post_url)}
                    >
                      {fbWatchProcessLoading === alert.post_url
                        ? 'Scraping du post...'
                        : '✓ Scraper le post'}
                    </button>
                    <button
                      type="button"
                      className="btn fb-watch-delete"
                      title="Supprimer cette alerte"
                      aria-label="Supprimer cette alerte"
                      onClick={() => deleteWatchedAlert(alert)}
                    >
                      🗑
                    </button>
                  </aside>
                </li>
                )
              })}
            </ul> : null}
          </div>
        ) : null}
      </section>

      <section id={SECTION_IDS.scrape} className="panel fb-primary-flow app-section">
        <h2>Scraping Facebook (Selenium)</h2>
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
          className={`btn primary${fbScrapeLoading ? ' is-loading' : ''}`}
          disabled={fbScrapeLoading}
          onClick={() => runFacebookScrape()}
        >
          {fbScrapeLoading ? (
            <span className="btn-loading-content">
              <span className="btn-loading-lottie" aria-hidden>
                <Lottie animationData={scrapeLoadingAnimation} loop autoplay />
              </span>
              Scraping… {fbScrapeElapsedSec}s
            </span>
          ) : (
            'Scraper les commentaires'
          )}
        </button>

        {fbScrapeData && fbScrapeMode === 'comments' ? (
          <p className="meta fb-scrape-count-meta">
            <strong>{fbScrapeData.comments_total}</strong> commentaire(s) avec profil Facebook exploitable.
            {fbScrapeData.comments_excluded_no_profile ? (
              <> · {fbScrapeData.comments_excluded_no_profile} commentaire(s) sans profil ont été exclu(s).</>
            ) : null}
          </p>
        ) : null}

        {fbScrapeData && fbScrapeMode === 'post' ? (() => {
          const post = buildPostPreviewParts(fbScrapeData)
          const result = fbScrapeRowResults[FB_POST_PREVIEW_ROW_KEY]
          const treatment = scrapeTreatmentStatus(result)
          const workflowLogs = result ? compactWorkflowLogs(result.workflow_logs) : []
          const dispatchTypes = fbDispatchableActionTypes(workflowLogs)
          const selectedAction = dispatchTypes.includes(fbDispatchPanelAction[FB_POST_PREVIEW_ROW_KEY])
            ? fbDispatchPanelAction[FB_POST_PREVIEW_ROW_KEY]
            : dispatchTypes[0] ?? null
          return (
            <div
              className={`fb-scrape-result fb-scrape-row-shell fb-scrape-row-shell--${treatment.key}`}
              role="status"
            >
              <div className="fb-scrape-row-head">
                <h3 className="fb-preview-heading">Publication détectée</h3>
                <ScrapeTreatmentBadge status={treatment} />
              </div>
              {treatment.detail ? (
                <p className={`fb-treat-detail fb-treat-detail--${treatment.key}`}>{treatment.detail}</p>
              ) : null}
              <div className="fb-preview-dual fb-scrape-comment-dual">
                <div className="fb-block fb-block-user" dir="auto">
                  <span className="fb-block-label">Utilisateur</span>
                  <p className="fb-block-text">{post.user}</p>
                  {fbScrapeData.post_preview_profile_url ? (
                    <div className="fb-contact-links">
                      <a
                        className="fb-open-facebook"
                        href={fbScrapeData.post_preview_profile_url}
                        target="_blank"
                        rel="noreferrer"
                      >
                        Ouvrir le profil ↗
                      </a>
                      {messengerUrlFromFacebookProfile(fbScrapeData.post_preview_profile_url) ? (
                        <a
                          className="fb-open-facebook"
                          href={messengerUrlFromFacebookProfile(fbScrapeData.post_preview_profile_url)}
                          target="_blank"
                          rel="noreferrer"
                        >
                          Ouvrir Messenger ↗
                        </a>
                      ) : null}
                    </div>
                  ) : (
                    <span className="fb-profile-unavailable">Profil Facebook non accessible</span>
                  )}
                </div>
                <div className="fb-block fb-block-comment" dir="auto">
                  <span className="fb-block-label">Réclamation dans la publication</span>
                  <p className="fb-block-text">{post.comment}</p>
                </div>
              </div>
              {!result ? (
                <div className="fb-post-categorize-action">
                  <button
                    type="button"
                    className="btn primary fb-scrape-action"
                    disabled={fbScrapeRowBusy === FB_POST_PREVIEW_ROW_KEY}
                    onClick={runIaOnPostPreview}
                  >
                    {fbScrapeRowBusy === FB_POST_PREVIEW_ROW_KEY
                      ? 'Catégorisation + workflow...'
                      : 'Catégoriser et traiter la publication'}
                  </button>
                </div>
              ) : null}
              {result ? (
                <>
                  <p className="meta">
                    <strong>Catégorie :</strong> {result.category} · <strong>Urgence :</strong>{' '}
                    {result.urgency} · <strong>Sentiment :</strong> {result.sentiment}
                    {categorizationSourceSuffix(result)}
                  </p>
                  <h4 className="fb-scrape-wf-title">Actions workflow</h4>
                  <ul className="actions">
                    {workflowLogs.map((log) => (
                      <li key={log.id}>
                        <span className="badge">{log.action_type}</span>
                        {log.detail}
                      </li>
                    ))}
                  </ul>
                  {dispatchTypes.length ? (
                    <div className="fb-scrape-dispatch">
                      <div className="fb-scrape-dispatch-tabs">
                        {dispatchTypes.map((actionType) => (
                          <button
                            key={actionType}
                            type="button"
                            className={`fb-scrape-dispatch-tab${selectedAction === actionType ? ' is-active' : ''}`}
                            onClick={() =>
                              setFbDispatchPanelAction((prev) => ({
                                ...prev,
                                [FB_POST_PREVIEW_ROW_KEY]: actionType,
                              }))
                            }
                          >
                            {actionType === 'email' ? 'E-mail' : actionType === 'sms' ? 'SMS' : 'Code promo'}
                          </button>
                        ))}
                      </div>
                      {selectedAction === 'email' || selectedAction === 'promo' ? (
                        <label className="field fb-scrape-dispatch-field">
                          <span>Email destinataire</span>
                          <input
                            type="email"
                            autoComplete="email"
                            value={
                              selectedAction === 'promo'
                                ? fbDispatchPromoEmail[FB_POST_PREVIEW_ROW_KEY] ?? ''
                                : fbDispatchEmail[FB_POST_PREVIEW_ROW_KEY] ?? ''
                            }
                            onChange={(e) => {
                              const setter = selectedAction === 'promo'
                                ? setFbDispatchPromoEmail
                                : setFbDispatchEmail
                              setter((prev) => ({
                                ...prev,
                                [FB_POST_PREVIEW_ROW_KEY]: e.target.value,
                              }))
                            }}
                            placeholder="client@exemple.com"
                          />
                        </label>
                      ) : null}
                      {selectedAction === 'sms' ? (
                        <label className="field fb-scrape-dispatch-field">
                          <span>Numéro mobile</span>
                          <input
                            type="tel"
                            autoComplete="tel"
                            value={fbDispatchPhone[FB_POST_PREVIEW_ROW_KEY] ?? ''}
                            onChange={(e) =>
                              setFbDispatchPhone((prev) => ({
                                ...prev,
                                [FB_POST_PREVIEW_ROW_KEY]: e.target.value,
                              }))
                            }
                            placeholder="+21691234567"
                          />
                        </label>
                      ) : null}
                      <button
                        type="button"
                        className="btn secondary fb-scrape-dispatch-btn"
                        disabled={!selectedAction || fbDispatchBusy === `${FB_POST_PREVIEW_ROW_KEY}-${selectedAction}`}
                        onClick={() => runFbDispatch(FB_POST_PREVIEW_ROW_KEY, selectedAction)}
                      >
                        {fbDispatchBusy === `${FB_POST_PREVIEW_ROW_KEY}-${selectedAction}`
                          ? 'Envoi en cours…'
                          : selectedAction === 'sms'
                            ? 'Envoyer le SMS'
                            : selectedAction === 'promo'
                              ? 'Envoyer le code promo'
                              : 'Envoyer l’e-mail'}
                      </button>
                    </div>
                  ) : null}
                </>
              ) : null}
            </div>
          )
        })() : null}

        {fbScrapeData && fbScrapeMode === 'comments' ? (
          <>
            <h3 className="fb-preview-heading">Commentaires du post</h3>
            {fbScrapeData.comments?.length ? (() => {
              const visible = fbScrapeData.comments
                .map((item, idx) => ({ item, idx, row: scrapedCommentDisplay(item) }))
                .filter((entry) => !entry.row.hideRow)
              const counts = { pending: 0, categorized: 0, done: 0 }
              for (const entry of visible) {
                counts[scrapeTreatmentStatus(fbScrapeRowResults[entry.idx]).key] += 1
              }
              return (
              <>
              <div className="fb-treat-summary" role="group" aria-label="Filtrer les commentaires par statut">
                <button
                  type="button"
                  className={`fb-treat-summary-item fb-treat-summary-item--done${fbScrapeStatusFilter === 'done' ? ' is-active' : ''}`}
                  aria-pressed={fbScrapeStatusFilter === 'done'}
                  onClick={() =>
                    setFbScrapeStatusFilter((prev) => (prev === 'done' ? null : 'done'))
                  }
                >
                  <strong>{counts.done}</strong> traité{counts.done > 1 ? 's' : ''}
                </button>
                <span className="fb-treat-summary-sep" aria-hidden>·</span>
                <button
                  type="button"
                  className={`fb-treat-summary-item fb-treat-summary-item--categorized${fbScrapeStatusFilter === 'categorized' ? ' is-active' : ''}`}
                  aria-pressed={fbScrapeStatusFilter === 'categorized'}
                  onClick={() =>
                    setFbScrapeStatusFilter((prev) => (prev === 'categorized' ? null : 'categorized'))
                  }
                >
                  <strong>{counts.categorized}</strong> catégorisé{counts.categorized > 1 ? 's' : ''}
                </button>
                <span className="fb-treat-summary-sep" aria-hidden>·</span>
                <button
                  type="button"
                  className={`fb-treat-summary-item fb-treat-summary-item--pending${fbScrapeStatusFilter === 'pending' ? ' is-active' : ''}`}
                  aria-pressed={fbScrapeStatusFilter === 'pending'}
                  onClick={() =>
                    setFbScrapeStatusFilter((prev) => (prev === 'pending' ? null : 'pending'))
                  }
                >
                  <strong>{counts.pending}</strong> à traiter
                </button>
                {fbScrapeStatusFilter ? (
                  <button
                    type="button"
                    className="fb-treat-summary-clear"
                    onClick={() => setFbScrapeStatusFilter(null)}
                  >
                    Tous
                  </button>
                ) : null}
              </div>
              <ul className="fb-scrape-list">
                {visible
                  .filter((entry) => {
                    if (!fbScrapeStatusFilter) return true
                    return (
                      scrapeTreatmentStatus(fbScrapeRowResults[entry.idx]).key ===
                      fbScrapeStatusFilter
                    )
                  })
                  .map(({ item, idx, row }) => {
                  const rowRes = fbScrapeRowResults[idx]
                  const treatment = scrapeTreatmentStatus(rowRes)
                  const displayWorkflowLogs = rowRes ? compactWorkflowLogs(rowRes.workflow_logs) : []
                  const scrapeDispatchTypes = fbDispatchableActionTypes(displayWorkflowLogs)
                  const selectedDispatchAction = scrapeDispatchTypes.includes(fbDispatchPanelAction[idx])
                    ? fbDispatchPanelAction[idx]
                    : scrapeDispatchTypes[0] ?? null
                  return (
                  <li
                    key={item.external_ref ? `${item.external_ref}-${idx}` : `fb-scrape-${idx}`}
                    className={`fb-scrape-row fb-scrape-row--${treatment.key}`}
                  >
                    <div className="fb-scrape-row-head">
                      <ScrapeTreatmentBadge status={treatment} />
                      {treatment.detail ? (
                        <span className={`fb-treat-detail fb-treat-detail--${treatment.key}`}>
                          {treatment.detail}
                        </span>
                      ) : null}
                    </div>
                    <div className="fb-preview-dual fb-scrape-comment-dual">
                      {row.showUser ? (
                        <div className="fb-block fb-block-user" dir="auto">
                          <span className="fb-block-label">Utilisateur</span>
                          <p className="fb-block-text">{row.user}</p>
                          {item.profile_url ? (
                            <div className="fb-contact-links">
                              <a
                                className="fb-open-facebook"
                                href={item.profile_url}
                                target="_blank"
                                rel="noreferrer"
                                title="Ouvre le profil Facebook détecté."
                              >
                                Ouvrir le profil ↗
                              </a>
                              {messengerUrlFromFacebookProfile(item.profile_url) ? (
                                <a
                                  className="fb-open-facebook"
                                  href={messengerUrlFromFacebookProfile(item.profile_url)}
                                  target="_blank"
                                  rel="noreferrer"
                                  title="Ouvre une conversation Messenger avec ce profil si Facebook l’autorise."
                                >
                                  Ouvrir Messenger ↗
                                </a>
                              ) : null}
                            </div>
                          ) : (
                            <span className="fb-profile-unavailable">
                              Profil Facebook non accessible
                            </span>
                          )}
                        </div>
                      ) : null}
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
                        {fbScrapeRowBusy === idx ? (
                          <span className="btn-loading-content">
                            <span className="btn-loading-lottie" aria-hidden>
                              <Lottie animationData={scrapeLoadingAnimation} loop autoplay />
                            </span>
                            IA + workflow...
                          </span>
                        ) : rowRes ? (
                          'Recatégoriser'
                        ) : (
                          'Catégoriser et traiter'
                        )}
                      </button>
                    </div>
                    {rowRes ? (
                      <div className="fb-scrape-result" role="status">
                        <p className="meta">
                          <strong>Catégorie :</strong> {rowRes.category} · <strong>Urgence :</strong>{' '}
                          {rowRes.urgency} · <strong>Sentiment :</strong>{' '}
                          {rowRes.sentiment}
                          {categorizationSourceSuffix(rowRes)}
                        </p>
                        {displayWorkflowLogs.length ? (
                          <>
                            <h4 className="fb-scrape-wf-title">Actions workflow</h4>
                            <ul className="actions">
                              {displayWorkflowLogs.map((log) => (
                                <li key={log.id}>
                                  <span className="badge">{log.action_type}</span>
                                  {log.detail}
                                </li>
                              ))}
                            </ul>
                            {scrapeDispatchTypes.length ? (
                              <div className="fb-scrape-dispatch">
                                <div className="fb-scrape-dispatch-tabs">
                                  {scrapeDispatchTypes.map((t) => (
                                    <button
                                      key={t}
                                      type="button"
                                      className={`fb-scrape-dispatch-tab${selectedDispatchAction === t ? ' is-active' : ''}`}
                                      onClick={() =>
                                        setFbDispatchPanelAction((prev) => ({ ...prev, [idx]: t }))
                                      }
                                    >
                                      {t === 'email'
                                        ? 'Email'
                                        : t === 'promo'
                                          ? 'Promo'
                                          : t === 'sms'
                                            ? 'SMS'
                                            : t}
                                    </button>
                                  ))}
                                </div>
                                {selectedDispatchAction === 'email' ? (
                                  <div className="fb-scrape-dispatch-block">
                                    <label className="field fb-scrape-dispatch-field">
                                      <span>Email destinataire</span>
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
                                        : treatment.key === 'done'
                                          ? 'Relancer l’e-mail'
                                          : 'Envoyer l’e-mail'}
                                    </button>
                                  </div>
                                ) : null}
                                {selectedDispatchAction === 'sms' ? (
                                  <div className="fb-scrape-dispatch-block">
                                    <label className="field fb-scrape-dispatch-field">
                                      <span>Numéro mobile</span>
                                      <input
                                        type="tel"
                                        autoComplete="off"
                                        value={fbDispatchPhone[idx] ?? ''}
                                        onChange={(e) =>
                                          setFbDispatchPhone((prev) => ({ ...prev, [idx]: e.target.value }))
                                        }
                                        placeholder="+21691234567 (obligatoire)"
                                      />
                                    </label>
                                    <button
                                      type="button"
                                      className="btn secondary fb-scrape-dispatch-btn"
                                      disabled={fbDispatchBusy === `${idx}-sms`}
                                      onClick={() => runFbDispatch(idx, 'sms')}
                                    >
                                      {fbDispatchBusy === `${idx}-sms`
                                        ? 'Envoi SMS…'
                                        : treatment.key === 'done'
                                          ? 'Relancer le SMS'
                                          : 'Envoyer le SMS'}
                                    </button>
                                  </div>
                                ) : null}
                                {selectedDispatchAction === 'promo' ? (
                                  <div className="fb-scrape-dispatch-block">
                                    <label className="field fb-scrape-dispatch-field">
                                      <span>Email destinataire (code promo)</span>
                                      <input
                                        type="email"
                                        autoComplete="off"
                                        value={fbDispatchPromoEmail[idx] ?? ''}
                                        onChange={(e) =>
                                          setFbDispatchPromoEmail((prev) => ({ ...prev, [idx]: e.target.value }))
                                        }
                                        placeholder="client@exemple.com"
                                      />
                                    </label>
                                    <button
                                      type="button"
                                      className="btn secondary fb-scrape-dispatch-btn"
                                      disabled={fbDispatchBusy === `${idx}-promo`}
                                      onClick={() => runFbDispatch(idx, 'promo')}
                                    >
                                      {fbDispatchBusy === `${idx}-promo`
                                        ? 'Envoi code promo…'
                                        : treatment.key === 'done'
                                          ? 'Relancer le code promo'
                                          : 'Envoyer le code promo'}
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
              {fbScrapeStatusFilter &&
              visible.every(
                (entry) =>
                  scrapeTreatmentStatus(fbScrapeRowResults[entry.idx]).key !== fbScrapeStatusFilter,
              ) ? (
                <p className="empty fb-treat-filter-empty">
                  Aucun commentaire pour ce filtre.
                  <button
                    type="button"
                    className="btn ghost"
                    onClick={() => setFbScrapeStatusFilter(null)}
                  >
                    Afficher tous
                  </button>
                </p>
              ) : null}
              </>
              )
            })() : (
              <p className="meta">
                {fbScrapeData.comments_excluded_no_profile
                  ? `${fbScrapeData.comments_excluded_no_profile} commentaire(s) ont été détectés, mais aucun profil Facebook exploitable n’a été trouvé.`
                  : 'Aucun commentaire détecté. Vérifiez l’URL, une session Chrome connectée à Facebook (FACEBOOK_SELENIUM_CHROME_USER_DATA_DIR), ou essayez une URL …/posts/… plutôt qu’un Reel.'}
              </p>
            )}
          </>
        ) : null}
      </section>

      <section id={SECTION_IDS.bot} className="panel app-section">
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
          {botLoading ? (
            <span className="btn-loading-content">
              <span className="btn-loading-lottie" aria-hidden>
                <Lottie animationData={scrapeLoadingAnimation} loop autoplay />
              </span>
              Analyse...
            </span>
          ) : (
            'Analyser'
          )}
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

      {false ? <section id={SECTION_IDS.newFeedback} className="panel app-section">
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
              {categorizationSourceSuffix(lastResult)}
            </p>
            <ul className="actions">
              {compactWorkflowLogs(lastResult.workflow_logs).map((log) => (
                <li key={log.id}>
                  <span className="badge">{log.action_type}</span>
                  {log.detail}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
      </section> : null}

      {historyPageOpen ? <section id={SECTION_IDS.history} className="panel app-section">
        <div className="panel-head">
          <div className="history-title-toggle">
            <h2>Historique</h2>
            <button
              type="button"
              className={`fb-watch-history-toggle${historyExpanded ? ' is-expanded' : ''}`}
              onClick={() => setHistoryExpanded((expanded) => !expanded)}
              aria-label={historyExpanded ? 'Masquer l’historique' : 'Afficher l’historique'}
              aria-expanded={historyExpanded}
            >
              <span className="fb-watch-history-arrow" aria-hidden="true">⌄</span>
            </button>
          </div>
          <div className="panel-head-actions">
            {filteredHistoryItems.length > 0 ? (
              <button
                type="button"
                className="btn ghost"
                disabled={historyDeleteBusy}
                onClick={toggleSelectAllHistory}
              >
                {allFilteredHistorySelected
                  ? 'Tout désélectionner'
                  : `Sélectionner tous (${filteredHistoryItems.length})`}
              </button>
            ) : null}
            {historySelected.size > 0 ? (
              <button
                type="button"
                className="btn primary"
                disabled={historyDeleteBusy}
                onClick={() => deleteSelectedHistory().catch((e) => setError(e.message))}
              >
                {historyDeleteBusy
                  ? 'Suppression…'
                  : `Supprimer (${historySelected.size})`}
              </button>
            ) : null}
          <button type="button" className="btn ghost" onClick={() => load().catch((e) => setError(e.message))}>
            Actualiser
          </button>
          </div>
        </div>
        {historyExpanded ? <>
        <div className="history-filter-bar">
          <div className="history-filter-top">
            <p className="history-filter-text">
              Filtre actif : <strong>{historyFilter?.label ?? 'Tous les retours'}</strong>
              <span className="history-filter-count">
                ({filteredHistoryItems.length} sur {items.length})
              </span>
            </p>
            <button
              type="button"
              className="btn ghost history-filter-clear"
              onClick={clearHistoryFilter}
              disabled={!historyFilter}
            >
              Effacer le filtre
            </button>
          </div>
          <div className="history-filter-quick">
            <span className="history-filter-quick-label">Urgence :</span>
            <button
              type="button"
              className={`history-filter-chip${!historyFilter ? ' is-active' : ''}`}
              onClick={() => applyUrgencyQuickFilter(null)}
            >
              Tous
            </button>
            <button
              type="button"
              className={`history-filter-chip${isUrgencyQuickActive('haute') ? ' is-active' : ''}`}
              onClick={() => applyUrgencyQuickFilter('haute')}
            >
              Haute
            </button>
            <button
              type="button"
              className={`history-filter-chip${isUrgencyQuickActive('moyenne') ? ' is-active' : ''}`}
              onClick={() => applyUrgencyQuickFilter('moyenne')}
            >
              Moyenne
            </button>
            <button
              type="button"
              className={`history-filter-chip${isUrgencyQuickActive('basse') ? ' is-active' : ''}`}
              onClick={() => applyUrgencyQuickFilter('basse')}
            >
              Basse
            </button>
          </div>
        </div>
        {items.length === 0 ? (
          <p className="empty">Aucun retour pour l’instant.</p>
        ) : filteredHistoryItems.length === 0 ? (
          <p className="empty">Aucun retour ne correspond à ce filtre.</p>
        ) : (
          <ul className="list">
            {filteredHistoryItems.map((f) => {
              const checked = historySelected.has(f.id)
              return (
                <li key={f.id} className="history-row">
                  <div
                    className={`card card-click history-card-main${checked ? ' is-history-selected' : ''}`}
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
                  </div>
                  <button
                    type="button"
                    className={`history-check${checked ? ' is-checked' : ''}`}
                    aria-pressed={checked}
                    aria-label={checked ? 'Désélectionner le retour' : 'Sélectionner le retour'}
                    onClick={(e) => {
                      e.stopPropagation()
                      toggleHistorySelect(f.id)
                    }}
                  >
                    {checked ? <span className="history-check-mark" aria-hidden>✓</span> : null}
                  </button>
              </li>
              )
            })}
          </ul>
        )}
        </> : null}
      </section> : null}

      <section id={SECTION_IDS.csv} className="panel app-section">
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
              showToast(
                `Import CSV terminé — ${s.imported ?? 0} importé(s), ${s.skipped ?? 0} ignoré(s).`,
              )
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
                  {categorizationSourceSuffix(detail)}
                </p>
                <h4>Actions / workflow</h4>
                <ul className="actions">
                  {compactWorkflowLogs(detail.workflow_logs).map((log) => (
                    <li key={log.id}>
                      <span className="badge">{log.action_type}</span>
                      {log.detail}
                      <span className="log-time">{formatDate(log.created_at)}</span>
                    </li>
                  ))}
                </ul>
                {fbDispatchableActionTypes(compactWorkflowLogs(detail.workflow_logs)).map((actionType) => {
                  const isSms = actionType === 'sms'
                  const value = isSms
                    ? fbDispatchPhone[detail.id] ?? ''
                    : actionType === 'promo'
                      ? fbDispatchPromoEmail[detail.id] ?? ''
                      : fbDispatchEmail[detail.id] ?? ''
                  const setValue = isSms
                    ? setFbDispatchPhone
                    : actionType === 'promo'
                      ? setFbDispatchPromoEmail
                      : setFbDispatchEmail
                  return (
                    <div key={actionType} className="fb-scrape-dispatch">
                      <label className="field fb-scrape-dispatch-field">
                        <span>{isSms ? 'Numéro mobile' : 'Email destinataire'}</span>
                        <input
                          type={isSms ? 'tel' : 'email'}
                          value={value}
                          onChange={(e) => setValue((prev) => ({ ...prev, [detail.id]: e.target.value }))}
                          placeholder={isSms ? '+21691234567' : 'client@exemple.com'}
                        />
                      </label>
                      <button
                        type="button"
                        className="btn secondary fb-scrape-dispatch-btn"
                        disabled={fbDispatchBusy === `detail-${actionType}`}
                        onClick={() => runDetailDispatch(actionType)}
                      >
                        {fbDispatchBusy === `detail-${actionType}`
                          ? 'Envoi en cours…'
                          : actionType === 'sms'
                            ? 'Envoyer le SMS'
                            : actionType === 'promo'
                              ? 'Envoyer le code promo'
                              : 'Envoyer l’e-mail'}
                      </button>
                    </div>
                  )
                })}
              </>
            ) : (
              <p>Impossible d’afficher le détail.</p>
            )}
          </div>
        </div>
      ) : null}
      <AssistantChat />
    </div>
  )
}
