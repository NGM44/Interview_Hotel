import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// In development the React app runs on Vite (5173) and sends /api to the FastAPI backend (8000).
export default defineConfig({
  plugins: [react()],
  server: { proxy: { '/api': 'http://127.0.0.1:8000' } },
})
