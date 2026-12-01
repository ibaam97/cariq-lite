import { useState, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api, setAccessToken, toErrorMessage } from '../api/client'

export function AuthPage({ mode }: { mode: 'login' | 'register' }) {
  const navigate = useNavigate()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const registering = mode === 'register'

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setError(null)
    setSubmitting(true)
    try {
      const response = registering
        ? await api.register(email, password)
        : await api.login(email, password)
      setAccessToken(response.access_token)
      navigate('/cars', { replace: true })
    } catch (caught) {
      setError(toErrorMessage(caught))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <main className="auth-wrap">
      <header className="topbar">
        <Link className="brand" to="/">
          CarIQ <span>Lite</span>
        </Link>
      </header>
      <div className="auth-spread">
      <aside className="manual-cover">
        <h2>Start with your owner’s manual.</h2>
        <p>Describe a warning light, an unfamiliar sound or a change in how your car feels. See what your manual says about it.</p>
      </aside>
      <section className="panel">
        <div>
          <h1>{registering ? 'Create your account' : 'Sign in to your garage'}</h1>
          <p className="muted">
            {registering ? 'Add your first car after you register.' : 'Access your cars and their manuals.'}
          </p>
        </div>
        <form className="stack" onSubmit={submit}>
          <div className="field">
            <label htmlFor="email">Email</label>
            <input
              autoComplete="email"
              id="email"
              maxLength={320}
              onChange={(event) => setEmail(event.target.value)}
              required
              type="email"
              value={email}
            />
          </div>
          <div className="field">
            <label htmlFor="password">Password</label>
            <input
              autoComplete={registering ? 'new-password' : 'current-password'}
              id="password"
              maxLength={72}
              minLength={8}
              onChange={(event) => setPassword(event.target.value)}
              required
              type="password"
              value={password}
            />
          </div>
          {error && <div className="alert error" role="alert">{error}</div>}
          <button className="button" disabled={submitting} type="submit">
            {submitting ? 'Please wait…' : registering ? 'Create account' : 'Sign in'}
          </button>
        </form>
        <p className="auth-footer muted">
          {registering ? 'Already have an account? ' : 'New to CarIQ Lite? '}
          <Link to={registering ? '/login' : '/register'}>
            {registering ? 'Sign in' : 'Create an account'}
          </Link>
        </p>
        <p className="auth-contact muted">
          Questions? <a href="mailto:info@bamboostic.com">info@bamboostic.com</a>
        </p>
      </section>
      </div>
    </main>
  )
}
