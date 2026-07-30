import { useId, useMemo } from 'react'

const SENTIMENT_COLORS = {
  négatif: '#ef4444',
  negatif: '#ef4444',
  negative: '#ef4444',
  neutre: '#94a3b8',
  positif: '#22c55e',
  positive: '#22c55e',
}

const URGENCY_COLORS = {
  haute: '#ef4444',
  moyenne: '#f59e0b',
  basse: '#38bdf8',
}

function colorFor(kind, key, index) {
  const k = (key || '').toLowerCase()
  if (kind === 'sentiment') return SENTIMENT_COLORS[k] || '#ff7900'
  if (kind === 'urgency') return URGENCY_COLORS[k] || '#ff7900'
  const palette = ['#ff7900', '#fb923c', '#f97316', '#ea580c', '#c2410c', '#fdba74']
  return palette[index % palette.length]
}

function formatDayLabel(iso) {
  try {
    const d = new Date(`${iso}T12:00:00`)
    return d.toLocaleDateString('fr-FR', { day: '2-digit', month: 'short' })
  } catch {
    return iso.slice(5)
  }
}

function LineChart({ series }) {
  const gradId = useId().replaceAll(':', '')
  const points = series?.length ? series : []
  const width = 560
  const height = 220
  const pad = { top: 18, right: 16, bottom: 36, left: 36 }
  const innerW = width - pad.left - pad.right
  const innerH = height - pad.top - pad.bottom
  const maxY = Math.max(1, ...points.map((p) => p.count))

  const coords = points.map((p, i) => {
    const x = pad.left + (points.length <= 1 ? innerW / 2 : (i / (points.length - 1)) * innerW)
    const y = pad.top + innerH - (p.count / maxY) * innerH
    return { ...p, x, y }
  })

  const line = coords.map((c, i) => `${i === 0 ? 'M' : 'L'} ${c.x} ${c.y}`).join(' ')
  const area =
    coords.length > 0
      ? `${line} L ${coords[coords.length - 1].x} ${pad.top + innerH} L ${coords[0].x} ${pad.top + innerH} Z`
      : ''

  const yTicks = [0, Math.round(maxY / 2), maxY]

  return (
    <svg className="dash-chart-svg" viewBox={`0 0 ${width} ${height}`} role="img" aria-label="Volume des retours sur 14 jours">
      <defs>
        <linearGradient id={`area-${gradId}`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="#ff7900" stopOpacity="0.35" />
          <stop offset="100%" stopColor="#ff7900" stopOpacity="0.02" />
        </linearGradient>
      </defs>
      {yTicks.map((t) => {
        const y = pad.top + innerH - (t / maxY) * innerH
        return (
          <g key={t}>
            <line x1={pad.left} x2={width - pad.right} y1={y} y2={y} className="dash-grid-line" />
            <text x={pad.left - 8} y={y + 4} className="dash-axis-label" textAnchor="end">
              {t}
            </text>
          </g>
        )
      })}
      {area ? <path d={area} fill={`url(#area-${gradId})`} /> : null}
      {line ? <path d={line} className="dash-line" fill="none" /> : null}
      {coords.map((c) => (
        <g key={c.date}>
          <circle cx={c.x} cy={c.y} r="3.5" className="dash-dot" />
          <title>
            {formatDayLabel(c.date)} : {c.count}
          </title>
        </g>
      ))}
      {coords
        .filter((_, i) => i % 2 === 0 || i === coords.length - 1)
        .map((c) => (
          <text key={`lbl-${c.date}`} x={c.x} y={height - 10} className="dash-axis-label" textAnchor="middle">
            {formatDayLabel(c.date)}
          </text>
        ))}
    </svg>
  )
}

function DonutChart({ mapObj, labelKind, title }) {
  const entries = useMemo(
    () => Object.entries(mapObj || {}).sort((a, b) => b[1] - a[1]),
    [mapObj],
  )
  const total = entries.reduce((s, [, v]) => s + v, 0) || 1
  const size = 168
  const stroke = 22
  const r = (size - stroke) / 2
  const c = 2 * Math.PI * r
  let offset = 0

  return (
    <div className="dash-donut-wrap">
      <svg className="dash-donut-svg" viewBox={`0 0 ${size} ${size}`} role="img" aria-label={title}>
        <circle cx={size / 2} cy={size / 2} r={r} className="dash-donut-track" strokeWidth={stroke} />
        {entries.map(([key, value], index) => {
          const len = (value / total) * c
          const el = (
            <circle
              key={key}
              cx={size / 2}
              cy={size / 2}
              r={r}
              fill="none"
              stroke={colorFor(labelKind, key, index)}
              strokeWidth={stroke}
              strokeDasharray={`${len} ${c - len}`}
              strokeDashoffset={-offset}
              strokeLinecap="butt"
              transform={`rotate(-90 ${size / 2} ${size / 2})`}
            >
              <title>
                {key} : {value}
              </title>
            </circle>
          )
          offset += len
          return el
        })}
        <text x="50%" y="48%" textAnchor="middle" className="dash-donut-center-value">
          {total === 1 && entries.length === 0 ? 0 : entries.reduce((s, [, v]) => s + v, 0)}
        </text>
        <text x="50%" y="60%" textAnchor="middle" className="dash-donut-center-label">
          total
        </text>
      </svg>
      <ul className="dash-legend">
        {entries.map(([key, value], index) => (
          <li key={key}>
            <span className="dash-legend-swatch" style={{ background: colorFor(labelKind, key, index) }} />
            <span className="dash-legend-label">{key}</span>
            <strong>{value}</strong>
            <span className="dash-legend-pct">{Math.round((value / total) * 100)}%</span>
          </li>
        ))}
      </ul>
    </div>
  )
}

function BarChart({ mapObj, labelKind, title }) {
  const entries = useMemo(
    () => Object.entries(mapObj || {}).sort((a, b) => b[1] - a[1]).slice(0, 6),
    [mapObj],
  )
  const max = Math.max(1, ...entries.map(([, v]) => v))
  return (
    <div className="dash-bars" aria-label={title}>
      {entries.map(([key, value], index) => (
        <div key={key} className="dash-bar-row">
          <div className="dash-bar-meta">
            <span>{key}</span>
            <strong>{value}</strong>
          </div>
          <div className="dash-bar-track">
            <div
              className="dash-bar-fill"
              style={{
                width: `${(value / max) * 100}%`,
                background: colorFor(labelKind, key, index),
              }}
            />
          </div>
        </div>
      ))}
    </div>
  )
}

export default function DashboardCharts({ stats }) {
  if (!stats) return null
  const byDay = stats.by_day?.length
    ? stats.by_day
    : Array.from({ length: 14 }, (_, i) => {
        const d = new Date()
        d.setDate(d.getDate() - (13 - i))
        return { date: d.toISOString().slice(0, 10), count: 0 }
      })

  const peak = Math.max(0, ...byDay.map((d) => d.count))
  const avg = byDay.length ? (byDay.reduce((s, d) => s + d.count, 0) / byDay.length).toFixed(1) : '0'

  return (
    <div className="dash-charts">
      <div className="dash-chart-card dash-chart-card--wide">
        <div className="dash-chart-head">
          <div>
            <h3>Volume sur 14 jours</h3>
            <p>Évolution quotidienne des retours collectés</p>
          </div>
          <div className="dash-chart-chips">
            <span className="dash-chip">Pic {peak}/j</span>
            <span className="dash-chip">Moy. {avg}/j</span>
          </div>
        </div>
        <LineChart series={byDay} />
      </div>

      <div className="dash-chart-card">
        <div className="dash-chart-head">
          <div>
            <h3>Répartition sentiment</h3>
            <p>Perception globale des clients</p>
          </div>
        </div>
        <DonutChart mapObj={stats.by_sentiment} labelKind="sentiment" title="Sentiment" />
      </div>

      <div className="dash-chart-card">
        <div className="dash-chart-head">
          <div>
            <h3>Top catégories</h3>
            <p>Principaux motifs de retour</p>
          </div>
        </div>
        <BarChart mapObj={stats.by_category} labelKind="category" title="Catégories" />
      </div>
    </div>
  )
}
