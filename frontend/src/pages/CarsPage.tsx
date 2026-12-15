import { useEffect, useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { api, type Car, type CarCreate, toErrorMessage } from '../api/client'
import { Header } from '../components/Header'
import { formatMileage, usePreferences } from '../api/usePreferences'

const CURRENT_YEAR = new Date().getFullYear()
const NEXT_YEAR = CURRENT_YEAR + 1

export function CarsPage() {
  const { preferences, preferencesError } = usePreferences()
  const [cars, setCars] = useState<Car[]>([])
  const [loading, setLoading] = useState(true)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [formError, setFormError] = useState<string | null>(null)
  const [make, setMake] = useState('')
  const [model, setModel] = useState('')
  const [year, setYear] = useState(String(CURRENT_YEAR))
  const [mileage, setMileage] = useState('0')

  useEffect(() => {
    let active = true
    api.getCars()
      .then((items) => {
        if (active) setCars(items)
      })
      .catch((caught: unknown) => {
        if (active) setError(toErrorMessage(caught))
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => { active = false }
  }, [])

  async function addCar(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setFormError(null)
    const parsedYear = Number(year)
    const parsedMileage = Number(mileage)
    const maximumYear = NEXT_YEAR
    if (!Number.isInteger(parsedYear) || parsedYear < 1950 || parsedYear > maximumYear) {
      setFormError(`Year must be between 1950 and ${maximumYear}.`)
      return
    }
    if (!Number.isInteger(parsedMileage) || parsedMileage < 0) {
      setFormError('Mileage must be a non-negative whole number.')
      return
    }
    const payload: CarCreate = {
      make: make.trim(),
      model: model.trim(),
      year: parsedYear,
      mileage: parsedMileage,
    }
    setSubmitting(true)
    try {
      const created = await api.createCar(payload)
      setCars((current) => [...current, created])
      setMake('')
      setModel('')
      setYear(String(CURRENT_YEAR))
      setMileage('0')
    } catch (caught) {
      setFormError(toErrorMessage(caught))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <main className="app-shell">
      <Header />
      <div className="page-heading garage-heading">
        <h1>Your garage</h1>
        <p>Choose a vehicle to open its manual or start a diagnosis.</p>
      </div>
      {error && <div className="alert error" role="alert">{error}</div>}
      {preferencesError && <div className="alert error" role="alert">Preferences could not be loaded: {preferencesError}</div>}
      <div className="garage-layout">
        <div className="garage-vehicles">
          {loading ? (
            <p className="loading">Loading your cars…</p>
          ) : cars.length ? (
            <section className="grid" aria-label="Your cars">
              {cars.map((car) => (
                <Link className="panel car-card" key={car.id} to={`/cars/${car.id}`}>
                  <div>
                    <h2>{car.make} {car.model}</h2>
                    <p className="muted">{car.year} · {formatMileage(car.mileage, preferences?.units ?? 'metric')}</p>
                  </div>
                  <span>Open vehicle</span>
                </Link>
              ))}
            </section>
          ) : (
            <section className="panel empty-state">
              <h2>No cars in your garage</h2>
              <p className="muted">Add a vehicle to upload its manual and start a diagnosis.</p>
            </section>
          )}
        </div>
        <section className="panel stack add-car-panel">
          <div>
            <h2>Add a car</h2>
          </div>
          <form className="stack" onSubmit={addCar}>
            <div className="form-grid">
              <div className="field">
                <label htmlFor="make">Make</label>
                <input id="make" maxLength={100} onChange={(event) => setMake(event.target.value)} required value={make} />
              </div>
              <div className="field">
                <label htmlFor="model">Model</label>
                <input id="model" maxLength={100} onChange={(event) => setModel(event.target.value)} required value={model} />
              </div>
              <div className="field">
                <label htmlFor="year">Year</label>
                <input id="year" max={NEXT_YEAR} min={1950} onChange={(event) => setYear(event.target.value)} required type="number" value={year} />
              </div>
              <div className="field">
                <label htmlFor="mileage">Mileage (km)</label>
                <input id="mileage" min={0} onChange={(event) => setMileage(event.target.value)} required type="number" value={mileage} />
              </div>
            </div>
            {formError && <div className="alert error" role="alert">{formError}</div>}
            <div><button className="button" disabled={submitting} type="submit">{submitting ? 'Adding…' : 'Add car'}</button></div>
          </form>
        </section>
      </div>
    </main>
  )
}
