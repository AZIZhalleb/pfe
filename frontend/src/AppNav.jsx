import { useEffect, useState } from 'react'

export const SECTION_IDS = {
  dashboard: 'section-dashboard',
  watch: 'section-watch',
  scrape: 'section-scrape',
  bot: 'section-bot',
  newFeedback: 'section-new-feedback',
  history: 'section-history',
  csv: 'section-csv',
}

const NAV_GROUPS = [
  {
    id: 'collecte',
    label: 'Collecte Facebook',
    icon: 'fb',
    sections: [
      { id: SECTION_IDS.dashboard, label: 'Tableau de bord', hint: 'Statistiques des retours' },
      { id: SECTION_IDS.watch, label: 'Veille Facebook', hint: 'Posts mentionnant Orange' },
      { id: SECTION_IDS.scrape, label: 'Scraping Selenium', hint: 'URL post / Reel' },
    ],
  },
  {
    id: 'ia',
    label: 'Traitement IA',
    icon: 'ia',
    sections: [
      { id: SECTION_IDS.bot, label: 'Assistant NLP', hint: 'Aperçu sans enregistrement' },
    ],
  },
  {
    id: 'donnees',
    label: 'Données',
    icon: 'data',
    sections: [
      { id: SECTION_IDS.history, label: 'Historique', hint: 'Liste des retours' },
      { id: SECTION_IDS.csv, label: 'Import CSV', hint: 'Réclamations en masse' },
    ],
  },
]

function scrollToSection(sectionId) {
  const el = document.getElementById(sectionId)
  if (!el) return
  el.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

export default function AppNav({ open, onClose, onNavigate }) {
  const [activeGroup, setActiveGroup] = useState(NAV_GROUPS[0].id)

  useEffect(() => {
    if (!open) return undefined
    const onKey = (e) => {
      if (e.key === 'Escape') onClose()
    }
    document.body.classList.add('nav-open')
    window.addEventListener('keydown', onKey)
    return () => {
      document.body.classList.remove('nav-open')
      window.removeEventListener('keydown', onKey)
    }
  }, [open, onClose])

  if (!open) return null

  const group = NAV_GROUPS.find((g) => g.id === activeGroup) ?? NAV_GROUPS[0]

  const go = (sectionId) => {
    onNavigate?.(sectionId)
    scrollToSection(sectionId)
    onClose()
  }

  return (
    <div className="nav-root" role="presentation">
      <button type="button" className="nav-backdrop" aria-label="Fermer le menu" onClick={onClose} />
      <aside id="app-navigation" className="nav-drawer" role="dialog" aria-modal="true" aria-label="Navigation">
        <div className="nav-drawer-head">
          <h2 className="nav-drawer-title">Navigation</h2>
          <button type="button" className="nav-close" aria-label="Fermer" onClick={onClose}>
            ×
          </button>
        </div>

        <div className="nav-drawer-body">
          <nav className="nav-categories" aria-label="Sections principales">
            {NAV_GROUPS.map((g) => (
              <button
                key={g.id}
                type="button"
                className={`nav-cat-btn${g.id === activeGroup ? ' is-active' : ''}`}
                onClick={() => setActiveGroup(g.id)}
              >
                <span className={`nav-cat-icon nav-cat-icon--${g.icon}`} aria-hidden />
                <span className="nav-cat-label">{g.label}</span>
              </button>
            ))}
          </nav>

          <div className="nav-links-pane">
            <p className="nav-links-heading">{group.label}</p>
            <ul className="nav-links">
              {group.sections.map((s) => (
                <li key={s.id}>
                  <button type="button" className="nav-link-item" onClick={() => go(s.id)}>
                    <span className="nav-link-text">
                      <span className="nav-link-label">{s.label}</span>
                      {s.hint ? <span className="nav-link-hint">{s.hint}</span> : null}
                    </span>
                    <span className="nav-link-chevron" aria-hidden>
                      ›
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          </div>
        </div>

        <div className="nav-drawer-foot">
          <span className="nav-foot-brand">Orange Tunisie</span>
          <span className="nav-foot-app">Retours clients</span>
        </div>
      </aside>
    </div>
  )
}
