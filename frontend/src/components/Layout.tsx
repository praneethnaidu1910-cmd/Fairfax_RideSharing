import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import styles from './Layout.module.css'

interface LayoutProps {
  children: ReactNode
}

export function Layout({ children }: LayoutProps) {
  return (
    <>
      <a href="#main-content" className={styles.skipLink}>
        Skip to main content
      </a>
      <header className={styles.header}>
        <nav className={styles.nav} aria-label="Main">
          <Link to="/" className={styles.brand}>
            Fairfax RideSharing
          </Link>
        </nav>
      </header>
      <main id="main-content" className={styles.main}>
        {children}
      </main>
    </>
  )
}
