import { describe, expect, it } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { Home } from './Home'

function renderHome() {
  render(
    <MemoryRouter>
      <Home />
    </MemoryRouter>,
  )
}

describe('Home', () => {
  it('explains what the app does', () => {
    renderHome()
    expect(
      screen.getByRole('heading', { name: /share rides around fairfax/i }),
    ).toBeInTheDocument()
  })

  it('links to posting a ride', () => {
    renderHome()
    expect(screen.getByRole('link', { name: /post a ride/i })).toHaveAttribute(
      'href',
      '/post',
    )
  })

  it('links to browsing open requests', () => {
    renderHome()
    expect(
      screen.getByRole('link', { name: /browse open requests/i }),
    ).toHaveAttribute('href', '/browse')
  })
})
