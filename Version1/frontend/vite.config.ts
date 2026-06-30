import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    host: '192.168.1.95',
    port: 5173,
    proxy: {
      '/api': {
<<<<<<< Updated upstream
        target: 'http://127.0.0.1:8000',
=======
        // target: 'http://127.0.0.1:8000', // LOCAL API ADDRESS, NOW USING SERVER
        target: 'http://localhost:8000',
>>>>>>> Stashed changes
        changeOrigin: true,
      },
    },
  },
})
