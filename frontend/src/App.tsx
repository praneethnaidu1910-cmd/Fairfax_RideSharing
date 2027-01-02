import { Route, Routes } from 'react-router-dom'
import { Layout } from './components/Layout'
import { Browse } from './pages/Browse'
import { Home } from './pages/Home'
import { MyRequest } from './pages/MyRequest'
import { NotFound } from './pages/NotFound'
import { PostRide } from './pages/PostRide'
import { ReportProblem } from './pages/ReportProblem'

export function App() {
  return (
    <Layout>
      <Routes>
        <Route path="/" element={<Home />} />
        <Route path="/post" element={<PostRide />} />
        <Route path="/browse" element={<Browse />} />
        <Route path="/mine/:id" element={<MyRequest />} />
        <Route path="/report/:requestId" element={<ReportProblem />} />
        <Route path="*" element={<NotFound />} />
      </Routes>
    </Layout>
  )
}

export default App
