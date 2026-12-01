import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import { AuthPage } from './AuthPage'

describe('AuthPage', () => {
  it('shows the information contact email as a mail link', () => {
    render(
      <MemoryRouter>
        <AuthPage mode="login" />
      </MemoryRouter>,
    )

    expect(screen.getByRole('link', { name: 'info@bamboostic.com' }))
      .toHaveAttribute('href', 'mailto:info@bamboostic.com')
  })
})
