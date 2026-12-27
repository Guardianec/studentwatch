import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'

export default defineConfig(({ mode }) => {
  const final = process.env.POSTUP_RC100 === '1'
  const studio = final || process.env.POSTUP_RC091 === '1'
  const pilot = studio || process.env.POSTUP_RC09 === '1'
  const deep = pilot || process.env.POSTUP_RC081 === '1'
  const rc = final ? '1.0.0' : studio ? '0.9.1' : pilot ? '0.9.0' : deep ? '0.8.1' : process.env.POSTUP_RC_ACTIVITY_AI === '1' ? '0.8-rc3' : process.env.POSTUP_RC_INSIGHTS === '1' ? '0.8-rc2'
    : process.env.POSTUP_RC08 === '1' ? '0.8.0' : process.env.POSTUP_RC07 === '1' ? '0.7.0' : ''
  const release = !rc
  const { POSTUP_DEV_API_ORIGIN = 'http://127.0.0.1:8000' } = rc ? {} : loadEnv(mode, process.cwd(), 'POSTUP_DEV_')
  const proxy = { '/api/': { target: POSTUP_DEV_API_ORIGIN, changeOrigin: false } }
  return {
    plugins: [react()],
    envDir: rc ? false : undefined,
    define: { __POSTUP_STUDIO__: release || studio, __POSTUP_PILOT__: release || pilot, __POSTUP_DEEP__: release || deep, __POSTUP_INSIGHTS__: release || deep || rc === '0.8-rc2' || rc === '0.8-rc3', __POSTUP_ACTIVITY_AI__: release || deep || rc === '0.8-rc3' },
    build: { outDir: rc ? '.qa/' + rc + '/web' : 'dist' },
    server: {
      host: '127.0.0.1',
      port: 1420,
      strictPort: true,
      watch: { ignored: ['**/src-tauri/**', '**/.venv/**', '**/.qa/**'] },
      proxy,
    },
    preview: { host: '127.0.0.1', port: 4173, strictPort: true, proxy },
  }
})
