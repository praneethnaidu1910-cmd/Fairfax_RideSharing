import { Link } from 'react-router-dom'
import styles from './Home.module.css'

export function Home() {
  return (
    <div className={styles.page}>
      <h1>Share rides around Fairfax, without sharing your address</h1>
      <p className={styles.lede}>
        Built for the ~1,000-person WhatsApp community coordinating rides
        across Fairfax, Ashburn, Herndon, Chantilly, Reston and nearby
        Northern Virginia towns. Post a ride once and get matched with
        someone going the same way at a similar time &mdash; no reposting
        every night, no handing your exact address to strangers.
      </p>

      <ul className={styles.features}>
        <li>
          <strong>Post a one-off trip or a recurring commute.</strong> Pick a
          time window and how many seats you need.
        </li>
        <li>
          <strong>Get matched automatically.</strong> New requests are
          compared against nearby pending ones as they come in &mdash; no
          browsing required.
        </li>
        <li>
          <strong>Your exact location stays private.</strong> Until you're
          matched, everyone else sees only a neighborhood-sized area and a
          widened time window. Exact pickup, drop-off and contact details go
          only to your matched partner.
        </li>
      </ul>

      <div className={styles.actions}>
        <Link to="/post" className={styles.primaryAction}>
          Post a ride
        </Link>
        <Link to="/browse" className={styles.secondaryAction}>
          Browse open requests
        </Link>
      </div>
    </div>
  )
}
