import { useEffect, useState, type FormEvent } from 'react'
import {
  api,
  type UserPreferencesUpdate,
  toErrorMessage,
} from '../api/client'
import { Header } from '../components/Header'

const defaults: UserPreferencesUpdate = {
  experience_level: 'intermediate',
  units: 'metric',
  detail_level: 'detailed',
}

const experienceOptions: {
  value: UserPreferencesUpdate['experience_level']
  label: string
  description: string
}[] = [
  { value: 'beginner', label: 'Beginner', description: 'Use plain labels and optional guidance.' },
  { value: 'intermediate', label: 'Intermediate', description: 'Use standard labels.' },
  { value: 'expert', label: 'Expert', description: 'Use technical labels.' },
]

const unitOptions: {
  value: UserPreferencesUpdate['units']
  label: string
  description: string
}[] = [
  { value: 'metric', label: 'Metric', description: 'Display vehicle mileage in km.' },
  { value: 'imperial', label: 'Imperial', description: 'Display vehicle mileage in miles.' },
]

const detailOptions: {
  value: UserPreferencesUpdate['detail_level']
  label: string
  description: string
}[] = [
  { value: 'brief', label: 'Brief', description: 'Keep interface guidance concise.' },
  { value: 'detailed', label: 'Detailed', description: 'Include extra interface guidance.' },
]

export function AccountPage() {
  const [preferences, setPreferences] = useState<UserPreferencesUpdate | null>(null)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  useEffect(() => {
    let active = true
    api.getPreferences()
      .then((response) => {
        if (active) setPreferences(response)
      })
      .catch((caught: unknown) => {
        if (active) setError(toErrorMessage(caught))
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => { active = false }
  }, [])

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!preferences) return
    setSaving(true)
    setError(null)
    setNotice(null)
    try {
      const saved = await api.updatePreferences({
        experience_level: preferences.experience_level,
        units: preferences.units,
        detail_level: preferences.detail_level,
      })
      setPreferences(saved)
      setNotice('Preferences saved.')
    } catch (caught) {
      setError(toErrorMessage(caught))
    } finally {
      setSaving(false)
    }
  }

  async function forget() {
    setSaving(true)
    setError(null)
    setNotice(null)
    try {
      const reset = await api.forgetPreferences()
      setPreferences(reset)
      setNotice('Preferences reset to the defaults.')
    } catch (caught) {
      setError(toErrorMessage(caught))
    } finally {
      setSaving(false)
    }
  }

  function update<K extends keyof UserPreferencesUpdate>(
    key: K,
    value: UserPreferencesUpdate[K],
  ) {
    setPreferences((current) => current ? { ...current, [key]: value } : current)
    setNotice(null)
  }

  return (
    <main className="app-shell">
      <Header />
      <div className="page-heading account-heading">
        <h1>Account</h1>
        <p>Choose how CarIQ presents information.</p>
      </div>
      {error && <div className="alert error" role="alert">{error}</div>}
      {loading ? (
        <p className="loading">Loading your preferences…</p>
      ) : preferences ? (
        <form className="panel preferences-panel" onSubmit={save}>
          <p className="preferences-note">
            These choices affect interface labels, guidance and mileage units. Diagnosis text and safety decisions are unchanged.
          </p>
          <fieldset className="preference-row" disabled={saving}>
            <legend>Experience</legend>
            <div className="preference-options">
              {experienceOptions.map((option) => (
                <label className="preference-option" key={option.value}>
                  <input
                    checked={preferences.experience_level === option.value}
                    name="experience_level"
                    onChange={() => update('experience_level', option.value)}
                    type="radio"
                    value={option.value}
                  />
                  <span><strong>{option.label}</strong><small>{option.description}</small></span>
                </label>
              ))}
            </div>
          </fieldset>
          <fieldset className="preference-row" disabled={saving}>
            <legend>Units</legend>
            <div className="preference-options">
              {unitOptions.map((option) => (
                <label className="preference-option" key={option.value}>
                  <input
                    checked={preferences.units === option.value}
                    name="units"
                    onChange={() => update('units', option.value)}
                    type="radio"
                    value={option.value}
                  />
                  <span><strong>{option.label}</strong><small>{option.description}</small></span>
                </label>
              ))}
            </div>
          </fieldset>
          <fieldset className="preference-row" disabled={saving}>
            <legend>Guidance length</legend>
            <div className="preference-options">
              {detailOptions.map((option) => (
                <label className="preference-option" key={option.value}>
                  <input
                    checked={preferences.detail_level === option.value}
                    name="detail_level"
                    onChange={() => update('detail_level', option.value)}
                    type="radio"
                    value={option.value}
                  />
                  <span><strong>{option.label}</strong><small>{option.description}</small></span>
                </label>
              ))}
            </div>
          </fieldset>
          {notice && <p className="alert success" role="status">{notice}</p>}
          <div className="preference-actions">
            <button className="button" disabled={saving} type="submit">
              {saving ? 'Saving…' : 'Save preferences'}
            </button>
            <button
              className="button secondary"
              disabled={saving}
              onClick={() => void forget()}
              type="button"
            >
              Forget preferences
            </button>
          </div>
        </form>
      ) : (
        <div className="panel">
          <p>Your preferences could not be loaded.</p>
          <button
            className="button secondary"
            onClick={() => setPreferences(defaults)}
            type="button"
          >
            Use defaults
          </button>
        </div>
      )}
    </main>
  )
}
