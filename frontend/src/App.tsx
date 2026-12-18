import { Route, Routes } from 'react-router-dom'
import { Layout } from './components/Layout'
import { Browse } from './pages/Browse'
import { Home } from './pages/Home'
import { NotFound } from './pages/NotFound'
import { PostRide } from './pages/PostRide'

export function App() {
  return (
    <Layout>
      <Routes>
        <Route path="/" element={<Home />} />
        <Route path="/post" element={<PostRide />} />
        <Route path="/browse" element={<Browse />} />
        <Route path="*" element={<NotFound />} />
      </Routes>
    </Layout>
  )
}

export default App
