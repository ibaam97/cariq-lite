import { Link, useNavigate } from 'react-router-dom'
import { clearAccessToken } from '../api/client'

export function Header() {
  const navigate = useNavigate()

  function signOut() {
    clearAccessToken()
    navigate('/login', { replace: true })
  }

  return (
    <header className="topbar">
      <Link className="brand" to="/cars">
        CarIQ <span>Lite</span>
      </Link>
      <nav className="topbar-actions" aria-label="Account navigation">
        <Link to="/account">Account</Link>
        <button className="button secondary small" onClick={signOut} type="button">
          Sign out
        </button>
      </nav>
    </header>
  )
}
