import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'
import { resolve } from 'path'

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')

  /**
   * Which backend the dev server proxies to.
   *
   * 'old' (the default) is the original experimental test server. 'new' is the
   * Django stack in Apps/Palimpsest. Nothing else in the app knows the
   * difference: the new server is mounted only at the canonical /api/vault/ and
   * /api/study/, and the legacy prefixes the app still sends are rewritten
   * below -- so no .vue file, store, composable or test changes to flip.
   *
   * process.env is read first so a single run can override without editing a
   * file (loadEnv only ever reads .env* files):
   *
   *     npm run dev        -> old server, exactly as before
   *     npm run dev:new    -> the stack in Apps/Palimpsest
   *
   * Reverting for good is deleting the API_SERVER line from .env.local.
   */
  const which = (process.env.API_SERVER ?? env.API_SERVER ?? 'old').toLowerCase()
  const usePalimpsest = which === 'new' || which === 'palimpsest'

  const legacyTarget = `http://${env.TESTSERVER_HOST}:${env.TESTSERVER_PORT}`
  const palimpsestTarget =
    `http://${env.PALIMPSEST_HOST ?? 'localhost'}:${env.PALIMPSEST_PORT ?? '19297'}`

  const apiTarget = usePalimpsest ? palimpsestTarget : legacyTarget

  // Media never flips. Book thumbnails live under /media/ on the old server, and
  // pointing this at a new stack that has no image tree would 404 every
  // thumbnail -- making Study Home look broken for a reason that has nothing to
  // do with the migration.
  const mediaTarget = legacyTarget

  /**
   * Legacy prefix -> canonical prefix, applied only against the new server.
   * The old server must receive its own paths untouched.
   *
   * All 50 distinct URLs the app holds are of the form
   * /testbooks/api/v1/<rest> or /teststudy/api/v1/<rest>, so pure prefix
   * substitution is enough and Django never has to know the old scheme existed.
   */
  const rewriteTo = (canonical: string) => (pattern: RegExp) =>
    usePalimpsest ? (path: string) => path.replace(pattern, canonical) : undefined

  console.info(
    `[palimpsest] API -> ${usePalimpsest ? 'NEW' : 'old'} (${apiTarget})` +
      `, media -> ${mediaTarget}`
  )

  return {
    plugins: [vue({
      template: {
        compilerOptions: {
          isCustomElement: tag => tag.startsWith('sl-')
        }
      }
    })],
    build: {
      outDir: '../Palimpsest/static',
      emptyOutDir: true,
      rollupOptions: {
        input: {
          shoelace: resolve(__dirname, 'src/shoelace.ts'),
          'palimpsest-web': resolve(__dirname, 'src/main.ts'),
        },
        output: {
          entryFileNames: '[name].js',
          chunkFileNames: '[name]-[hash].js',
          assetFileNames: '[name][extname]',
        },
      },
    },
    server: {
      port: 5174,
      proxy: {
        '/testbooks': {
          target: apiTarget,
          changeOrigin: true,
          rewrite: rewriteTo('/api/vault')(/^\/testbooks\/api\/v1/),
        },
        '/teststudy': {
          target: apiTarget,
          changeOrigin: true,
          rewrite: rewriteTo('/api/study')(/^\/teststudy\/api\/v1/),
        },
        // The canonical scheme, so canonical routes can be exercised through the
        // dev server now and the eventual frontend sweep needs no config change.
        '/api': {
          target: apiTarget,
          changeOrigin: true,
        },
        '/media': {
          target: mediaTarget,
          changeOrigin: true,
        },
        // Deliberately NOT proxied: /admin. The Vue router owns /admin and its
        // children, so proxying it would make the app's own staff screens
        // unreachable in development. Django's admin is at /django-admin/ on
        // the stack's own port (see Apps/Palimpsest/README.md).
      },
    },
  }
})
