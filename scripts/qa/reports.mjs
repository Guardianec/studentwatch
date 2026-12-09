import assert from 'node:assert/strict'
import { execFileSync, spawn } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { mkdirSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { createServer } from 'node:net'
import { resolve } from 'node:path'
import { setTimeout as wait } from 'node:timers/promises'

const require = createRequire(new URL('../../.qa/package.json', import.meta.url))
const axe = require('axe-core')
const { chromium } = require('playwright-core')
const out = resolve('.qa/0.6.0')
const base = 'http://127.0.0.1:18506'
let debugPort = 19606
const profile = resolve(out, 'webview-' + randomUUID())
const password = 'Postup-Demo-060!'
const log = []
let desktop, native, browser, page, backend
mkdirSync(out, { recursive: true })

const exactText = (view, name) => view.getByText(name, { exact: true }).first()
const heading = (view, name) => view.getByRole('heading', { name, exact: true }).waitFor()
const button = (view, name) => view.getByRole('button', { name, exact: true })
const link = (view, name) => view.getByRole('link', { name, exact: true })
const field = (name) => page.getByRole('combobox', { name: new RegExp('^' + name) })
const kill = (pid) => {
  if (pid) try { execFileSync('taskkill.exe', ['/PID', String(pid), '/T', '/F'], { stdio: 'ignore', windowsHide: true }) } catch {}
}

async function free(port) {
  const check = createServer()
  await new Promise((done, reject) => check.once('error', reject).listen(port, '127.0.0.1', done))
  await new Promise((done) => check.close(done))
}

async function ready(url) {
  for (let attempt = 0; attempt < 80; attempt++) {
    try {
      const res = await fetch(url, { signal: AbortSignal.timeout(450) })
      if (res.ok) return res.json()
    } catch {}
    await wait(250)
  }
  throw new Error('Unavailable: ' + url)
}

async function openWindows() {
  await free(debugPort)
  const debug = 'http://127.0.0.1:' + debugPort
  const env = { ...process.env, WEBVIEW2_USER_DATA_FOLDER: profile,
    WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS: '--remote-debugging-port=' + debugPort + ' --remote-debugging-address=127.0.0.1' }
  if (env.POSTUP_QA_SHORTCUT) {
    const command = '(Start-Process -FilePath $env:POSTUP_QA_SHORTCUT -WindowStyle Hidden -PassThru).Id'
    desktop = Number(execFileSync('pwsh.exe', ['-NoProfile', '-Command', command], { env, encoding: 'utf8', windowsHide: true }).trim())
  } else {
    const exe = env.POSTUP_QA_EXE || resolve(out, 'target/x86_64-pc-windows-msvc/release/postup.exe')
    desktop = spawn(exe, [], { env, windowsHide: true, stdio: 'ignore' }).pid
  }
  assert.ok(desktop)
  const engine = await ready(debug + '/json/version')
  native = await chromium.connectOverCDP(debug)
  page = native.contexts()[0].pages()[0]
  if (!log.some((line) => line.includes('WebView2'))) log.push('WebView2 ' + engine.Browser + (env.POSTUP_QA_SHORTCUT ? ' from Start menu shortcut' : ' from executable'))
}

async function closeWindows() {
  await native?.close()
  kill(desktop)
  native = undefined
  desktop = undefined
  page = undefined
  debugPort++
}

async function login(view, username) {
  await view.getByLabel('Логін').fill(username)
  await view.getByLabel('Пароль', { exact: true }).fill(password)
  await button(view, 'Увійти').click()
}

async function screenshot(view, name, fullPage = false) {
  await view.evaluate(() => window.scrollTo(0, 0))
  await view.screenshot({ path: resolve(out, name + '.png'), animations: 'disabled', fullPage })
}

async function axeCheck(view, label) {
  await view.evaluate(axe.source)
  const issues = await view.evaluate(async () => (await axe.run({ runOnly: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'] }))
    .violations.map(({ id, nodes }) => ({ id, nodes: nodes.map((node) => node.target) })))
  assert.deepEqual(issues, [], label)
  log.push(label + ' · axe 0 violations')
}

async function metric(key, value) {
  await page.locator('[data-metric="' + key + '"]').filter({ hasText: new RegExp('^' + value + '$') }).waitFor()
}

try {
  await free(18506)
  await free(19606)
  backend = spawn('pwsh.exe', ['-NoProfile', '-File', 'scripts/qa/start-reports.ps1'], { windowsHide: true, stdio: 'inherit' })
  assert.equal((await ready(base + '/api/health/')).version, '0.6.0')
  browser = await chromium.launch({ executablePath: process.env.POSTUP_QA_CHROME || 'C:/Program Files/Google/Chrome/Application/chrome.exe' })
  for (const width of [390, 1280]) {
    const pupil = await browser.newPage({ viewport: { width, height: 850 } })
    await pupil.goto(base)
    await login(pupil, 'demo-daryna')
    await link(pupil, 'Портфоліо').click()
    await heading(pupil, 'Портфоліо')
    await link(pupil, 'Мої рейтингові бали').click()
    await exactText(pupil, '342,50').waitFor()
    assert.equal(await pupil.evaluate(async () => (await fetch('/api/teacher/reports/')).status), 403)
    assert.equal(await pupil.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true)
    await screenshot(pupil, 'student-' + width)
    await pupil.close()
  }
  log.push('Chrome ' + browser.version() + ' · student portfolio, rating 342.50 and reports forbidden at 390/1280px')

  await openWindows()
  await heading(page, 'Підключіть Поступ')
  const address = page.getByLabel('Адреса сервера')
  await address.fill(base + '/not-an-origin')
  await button(page, 'Перевірити й продовжити').click()
  await page.getByRole('alert').filter({ hasText: 'без шляху' }).waitFor()
  await screenshot(page, 'setup-error')
  await address.fill('http://localhost:18506')
  await axeCheck(page, 'Setup connection')
  await screenshot(page, 'setup-connection')
  await address.focus()
  await page.keyboard.press('Enter')
  await heading(page, 'Вхід для вчителя')
  await exactText(page, 'Сервер Поступу 0.6.0 доступний.').waitFor()
  await login(page, 'demo-teacher')
  await heading(page, 'З чого почати?')
  await screenshot(page, 'setup-first-action')
  await page.getByRole('button', { name: /^Сформувати звіт/ }).click()
  await heading(page, 'Академічний звіт')
  for (const [key, value] of Object.entries({ students: 6, records: 15, shares: 19, confirmed: 13, teams: 1, team_participations: 2, rating_count: 7 })) {
    await metric(key, value)
  }
  await axeCheck(page, 'Report')
  await screenshot(page, 'teacher-report')
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true)
  const download = page.waitForEvent('download')
  await button(page, 'Експортувати CSV').click()
  const received = await download
  assert.equal(received.suggestedFilename(), 'postup-report-2026.csv')
  await received.saveAs(resolve(out, 'report-example.csv'))
  await button(page, 'Вигляд для друку').click()
  await exactText(page, 'Перегляд перед друком').waitFor()
  assert.equal(await page.locator('.report-sources tbody tr').count(), 15)
  await axeCheck(page, 'Print preview')
  await screenshot(page, 'print-preview')
  await button(page, 'До звіту').click()
  await field('Група').selectOption({ label: 'Б · Олімпіадна підготовка' })
  await metric('shares', 4)
  await metric('confirmed', 2)
  await field('Група').selectOption('')
  await field('Участь').selectOption('team')
  await metric('records', 3)
  await metric('teams', 1)
  await metric('team_participations', 2)
  await field('Навчальний рік').selectOption('2025')
  await exactText(page, 'У вибраному обсязі немає досягнень. Спробуйте змінити рік, групу або фільтр.').waitFor()
  await screenshot(page, 'empty-report')
  await link(page, 'Рейтинг').click()
  await heading(page, 'Рейтинг досягнень')
  await exactText(page, '242,50').waitFor()
  await button(page, 'Вийти').click()
  await heading(page, 'Вхід для вчителя')
  await closeWindows()
  await openWindows()
  await heading(page, 'Вхід для вчителя')
  assert.equal(await page.evaluate(() => window.__TAURI_INTERNALS__.invoke('api_origin')), 'http://localhost:18506')
  log.push('Setup error, verified address, teacher sign-in, first report, saved address and no repeated wizard on restart')

  await login(page, 'demo-print')
  await link(page, 'Звіти').click()
  await metric('records', 40)
  await metric('shares', 40)
  await metric('confirmed', 0)
  await button(page, 'Вигляд для друку').click()
  await exactText(page, 'Перегляд перед друком').waitFor()
  const cdp = await page.context().newCDPSession(page)
  const pdf = await cdp.send('Page.printToPDF', { preferCSSPageSize: true, printBackground: false })
  writeFileSync(resolve(out, 'report-print.pdf'), Buffer.from(pdf.data, 'base64'))
  log.push('WebView2 rendered a 40-row A4 report with print backgrounds disabled')

  await page.evaluate(() => window.addEventListener('beforeprint', () => sessionStorage.setItem('qa-native-print', '1'), { once: true }))
  const dismissPreview = setTimeout(() => {
    const command = `$shell=New-Object -ComObject WScript.Shell; if ($shell.AppActivate(${desktop})) { $shell.SendKeys('{ESC}') }`
    try { execFileSync('pwsh.exe', ['-NoProfile', '-Command', command], { windowsHide: true, stdio: 'ignore', timeout: 5000 }) } catch {}
  }, 2500)
  try {
    await button(page, 'Друкувати').click()
    await page.waitForFunction(() => sessionStorage.getItem('qa-native-print') === '1', undefined, { timeout: 12000 })
    log.push('Print action reached the native WebView2 print event')
  } finally {
    clearTimeout(dismissPreview)
  }
  await button(page, 'До звіту').click()
  await button(page, 'Вийти').click()
  await heading(page, 'Вхід для вчителя')
  console.log(log.join('\n'))
} catch (error) {
  log.push(`${error.name}: ${error.message}`)
  if (page && !page.isClosed()) await screenshot(page, 'failure').catch(() => {})
  throw error
} finally {
  writeFileSync(resolve(out, 'qa-results.txt'), log.join('\n') + '\n')
  await native?.close()
  kill(desktop)
  await browser?.close()
  kill(backend?.pid)
}
