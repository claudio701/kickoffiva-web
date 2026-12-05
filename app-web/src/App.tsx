import { Routes, Route } from 'react-router'
import Home from './pages/Home'
import Cierre from './pages/Cierre'
import Login from "./pages/Login"
import NotFound from "./pages/NotFound"
import Admin from "./pages/Admin"
import Terminos from "./pages/Terminos"
import Privacidad from "./pages/Privacidad"

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<Home />} />
      <Route path="/app" element={<Cierre />} />
      <Route path="/admin" element={<Admin />} />
      <Route path="/login" element={<Login />} />
      <Route path="/terminos" element={<Terminos />} />
      <Route path="/privacidad" element={<Privacidad />} />
      <Route path="*" element={<NotFound />} />
    </Routes>
  )
}
