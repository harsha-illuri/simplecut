import { join } from 'node:path'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'electron-vite'

const page = (name: string) => join(import.meta.dirname, 'src/renderer', name)

export default defineConfig({
  main: {},
  // A sandboxed preload can't be an ES module.
  preload: { build: { rollupOptions: { output: { format: 'cjs', entryFileNames: '[name].cjs' } } } },
  renderer: {
    plugins: [react(), {
      name: 'dev-csp',  // live reload needs an inline script; the built app never allows one
      apply: 'serve',
      transformIndexHtml: (html) => html.replace("default-src 'self';", "default-src 'self'; script-src 'self' 'unsafe-inline';"),
    }],
    server: { fs: { allow: [join(import.meta.dirname, '..')] } },
    build: { assetsInlineLimit: 0, rollupOptions: { input: { index: page('index.html'), gallery: page('gallery.html'), player: page('player.html') } } },
  },
})
