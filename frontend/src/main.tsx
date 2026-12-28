import React from 'react'
import ReactDOM from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import App from './App'
import { AppProvider } from './ctx'
import { SignedIn } from './components/session'
import './index.css'

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode><BrowserRouter><SignedIn><AppProvider><App /></AppProvider></SignedIn></BrowserRouter></React.StrictMode>)
