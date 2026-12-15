import { useEffect, useState } from 'react'
import { api, type UserPreferences, toErrorMessage } from './client'

export function usePreferences() {
  const [preferences, setPreferences] = useState<UserPreferences | null>(null)
  const [preferencesError, setPreferencesError] = useState<string | null>(null)

  useEffect(() => {
    let active = true
    api.getPreferences()
      .then((value) => { if (active) setPreferences(value) })
      .catch((error: unknown) => {
        if (active) setPreferencesError(toErrorMessage(error))
      })
    return () => { active = false }
  }, [])

  return { preferences, preferencesError }
}

export function formatMileage(kilometres: number, units: UserPreferences['units']) {
  return units === 'imperial'
    ? `≈ ${Math.round(kilometres / 1.609344).toLocaleString()} mi`
    : `${kilometres.toLocaleString()} km`
}
