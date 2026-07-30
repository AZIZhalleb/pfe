import { useState } from 'react'
import { setSession } from './auth.js'

const API_BASE = import.meta.env.VITE_API_URL ?? 'http://127.0.0.1:18080'

async function postAuth(path, body) {
  let res
  try {
    res = await fetch(`${API_BASE}${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    })
  } catch {
    throw new Error(`Connexion impossible vers ${API_BASE}. Démarre l’API puis réessaie.`)
  }
  const data = await res.json().catch(() => null)
  if (!res.ok) {
    const detail = data?.detail ?? res.statusText
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail))
  }
  return data
}

function Field({ label, children }) {
  return (
    <label className="auth-field">
      <span className="auth-field-label">{label}</span>
      {children}
    </label>
  )
}

function submitLabelFor(mode) {
  if (mode === 'login') return 'Se connecter'
  if (mode === 'register') return 'Créer mon compte'
  return 'Réinitialiser le mot de passe'
}

function authSubtitle(mode) {
  if (mode === 'forgot') {
    return 'Réinitialisez votre mot de passe avec votre email et votre matricule Orange.'
  }
  return 'Espace opérateur — créez un compte ou connectez-vous pour accéder à l’outil.'
}

async function handleRegister({ email, password, fullName, matricule, switchMode, setInfo }) {
  await postAuth('/auth/register', {
    email,
    password,
    full_name: fullName,
    matricule,
  })
  switchMode('login')
  setInfo('Compte créé. Connectez-vous avec votre email et mot de passe.')
}

async function handleForgot({ email, password, confirmPassword, matricule, switchMode, setInfo }) {
  if (password !== confirmPassword) {
    throw new Error('Les deux mots de passe ne correspondent pas.')
  }
  const data = await postAuth('/auth/forgot-password', {
    email,
    matricule,
    new_password: password,
  })
  switchMode('login')
  setInfo(data.message || 'Mot de passe mis à jour. Connectez-vous.')
}

function AuthModeNav({ mode, switchMode }) {
  if (mode === 'forgot') {
    return (
      <button type="button" className="auth-back" onClick={() => switchMode('login')}>
        ← Retour à la connexion
      </button>
    )
  }
  return (
    <div className="auth-tabs" role="tablist">
      <button
        type="button"
        role="tab"
        className={mode === 'login' ? 'is-active' : ''}
        aria-selected={mode === 'login'}
        onClick={() => switchMode('login')}
      >
        Connexion
      </button>
      <button
        type="button"
        role="tab"
        className={mode === 'register' ? 'is-active' : ''}
        aria-selected={mode === 'register'}
        onClick={() => switchMode('register')}
      >
        Créer un compte
      </button>
    </div>
  )
}

function MatriculeField({ value, onChange }) {
  return (
    <Field label="Matricule Orange">
      <input
        value={value}
        onChange={onChange}
        required
        minLength={2}
        autoComplete="off"
        placeholder="OR-12345"
      />
    </Field>
  )
}

function AuthFormBody({
  mode,
  fullName,
  setFullName,
  matricule,
  setMatricule,
  email,
  setEmail,
  password,
  setPassword,
  confirmPassword,
  setConfirmPassword,
  error,
  info,
  busy,
}) {
  return (
    <>
      {mode === 'register' ? (
        <>
          <Field label="Nom complet">
            <input
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
              required
              minLength={2}
              autoComplete="name"
              placeholder="Aziz Halleb"
            />
          </Field>
          <MatriculeField value={matricule} onChange={(e) => setMatricule(e.target.value)} />
        </>
      ) : null}

      {mode === 'forgot' ? (
        <MatriculeField value={matricule} onChange={(e) => setMatricule(e.target.value)} />
      ) : null}

      <Field label="Email">
        <input
          type="email"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          required
          autoComplete="username"
          placeholder="operateur@orange.tn"
        />
      </Field>

      <Field label={mode === 'forgot' ? 'Nouveau mot de passe' : 'Mot de passe'}>
        <input
          type="password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          required
          minLength={mode === 'login' ? 1 : 6}
          autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
        />
      </Field>

      {mode === 'forgot' ? (
        <Field label="Confirmer le mot de passe">
          <input
            type="password"
            value={confirmPassword}
            onChange={(e) => setConfirmPassword(e.target.value)}
            required
            minLength={6}
            autoComplete="new-password"
          />
        </Field>
      ) : null}

      {error ? (
        <p className="msg error" role="alert">
          {error}
        </p>
      ) : null}
      {info ? <output className="msg success">{info}</output> : null}

      <button type="submit" className="btn primary auth-submit" disabled={busy}>
        {busy ? 'Patientez…' : submitLabelFor(mode)}
      </button>
    </>
  )
}

export default function AuthScreen({ onAuthenticated }) {
  const [mode, setMode] = useState('login')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [fullName, setFullName] = useState('')
  const [matricule, setMatricule] = useState('')
  const [error, setError] = useState(null)
  const [info, setInfo] = useState(null)
  const [busy, setBusy] = useState(false)

  function switchMode(next) {
    setMode(next)
    setError(null)
    setInfo(null)
    setPassword('')
    setConfirmPassword('')
  }

  async function submit(e) {
    e.preventDefault()
    setError(null)
    setInfo(null)
    setBusy(true)
    try {
      if (mode === 'register') {
        await handleRegister({ email, password, fullName, matricule, switchMode, setInfo })
        return
      }
      if (mode === 'forgot') {
        await handleForgot({ email, password, confirmPassword, matricule, switchMode, setInfo })
        return
      }
      const data = await postAuth('/auth/login', { email, password })
      setSession(data.access_token, data.user)
      onAuthenticated(data.user)
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="auth-page">
      <div className="auth-card">
        <img src="/orange-logo.png" alt="Orange" className="auth-logo" width={56} height={56} />
        <h1 className="auth-title">Service client Orange</h1>
        <p className="auth-subtitle">{authSubtitle(mode)}</p>

        <AuthModeNav mode={mode} switchMode={switchMode} />

        <form className="auth-form" onSubmit={submit}>
          <AuthFormBody
            mode={mode}
            fullName={fullName}
            setFullName={setFullName}
            matricule={matricule}
            setMatricule={setMatricule}
            email={email}
            setEmail={setEmail}
            password={password}
            setPassword={setPassword}
            confirmPassword={confirmPassword}
            setConfirmPassword={setConfirmPassword}
            error={error}
            info={info}
            busy={busy}
          />

          {mode === 'login' ? (
            <button type="button" className="auth-forgot-link" onClick={() => switchMode('forgot')}>
              Mot de passe oublié ?
            </button>
          ) : null}
        </form>
      </div>
    </div>
  )
}
