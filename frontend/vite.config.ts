import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  build: {
    // The two codec vendors are independently cached and stay below this bound;
    // application/feature chunks remain substantially smaller.
    chunkSizeWarningLimit: 550,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes('/node_modules/mediabunny/')) return 'media-conversion'
          if (id.includes('/node_modules/hls.js/')) return 'hls'
          if (id.includes('/node_modules/wavesurfer.js/')) return 'waveform'
          if (id.includes('/node_modules/@tanstack/')) return 'query'
          if (id.includes('/node_modules/react') || id.includes('/node_modules/scheduler/')) {
            return 'react'
          }
          if (id.includes('/node_modules/')) return 'vendor'
          if (
            id.includes('/src/pages/VideoEditorPage')
            || id.includes('/src/pages/EditorProjectsPage')
          ) return 'editor'
          if (
            id.includes('/src/pages/FaceReplacementPage')
            || id.includes('/src/pages/BatchRendersPage')
          ) return 'rendering'
          if (
            id.includes('/src/pages/Voice')
            || id.includes('/src/pages/RealtimePage')
            || id.includes('/src/pages/SpeakersPage')
          ) return 'voice'
          if (
            id.includes('/src/pages/SettingsPage')
            || id.includes('/src/pages/UsersPage')
            || id.includes('/src/pages/DeveloperPage')
            || id.includes('/src/pages/ModelProvidersPage')
          ) return 'administration'
        },
      },
    },
  },
  server: {
    proxy: {
      '/api': {
        target: 'http://localhost:8100',
        ws: true,
      },
    },
  },
})
