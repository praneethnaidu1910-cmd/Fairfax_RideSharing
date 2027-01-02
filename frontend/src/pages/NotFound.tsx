import { Link } from 'react-router-dom'

export function NotFound() {
  return (
    <div role="status">
      <h1>This page isn't built yet</h1>
      <p>
        The React frontend is being built one page at a time. Try{' '}
        <Link to="/">the home page</Link> for now.
      </p>
    </div>
  )
}
