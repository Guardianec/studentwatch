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
const output = resolve('.qa', '0.5.0')
mkdirSync(output, { recursive: true })
const report = []
const base = 'http://127.0.0.1:18505'
const debugging = 'http://127.0.0.1:19505'
const password = 'QA-ranking-' + randomUUID()
const env = { ...process.env, PYTHON_DOTENV_DISABLED: '1', POSTUP_MODE: 'development',
  POSTUP_DATABASE_URL: '', POSTUP_DB_NAME: '', POSTUP_SERVE_WEB: '1',
  POSTUP_SQLITE_PATH: resolve(output, 'acceptance-' + randomUUID() + '.sqlite3'), POSTUP_QA_PASSWORD: password }
const python = process.env.POSTUP_QA_PYTHON || resolve('.venv/Scripts/python.exe')
const manage = (...args) => execFileSync(python, ['server/manage.py', ...args], { env, windowsHide: true, stdio: 'inherit' })

async function assertFree(port) {
  const check = createServer()
  await new Promise((done, reject) => check.once('error', reject).listen(port, '127.0.0.1', done))
  await new Promise((done) => check.close(done))
}

async function ready(url, child) {
  for (let attempts = 0; attempts < 80; attempts++) {
    if (child.exitCode !== null) throw new Error('Process exited with status ' + child.exitCode)
    try {
      const response = await fetch(url, { signal: AbortSignal.timeout(600) })
      if (response.ok) return response.json()
    } catch {}
    await wait(250)
  }
  throw new Error('Unavailable: ' + url)
}

await assertFree(18505)
await assertFree(19505)
manage('migrate', '--noinput')
manage('shell', '-c', "exec(open('scripts/qa/ranking-seed.py', encoding='utf-8').read())")
delete env.POSTUP_QA_PASSWORD
const server = spawn(python, ['-u', 'server/manage.py', 'runserver', '127.0.0.1:18505', '--insecure', '--noreload'],
  { env, windowsHide: true, stdio: 'inherit' })
let browser, native, desktop, teacher

const heading = (page, name) => page.getByRole('heading', { name, exact: true }).waitFor()
async function snap(page, name) {
  await page.evaluate(() => window.scrollTo(0, 0))
  await page.screenshot({ path: resolve(output, name + '.png'), fullPage: true, animations: 'disabled' })
}
const text = (page, name) => page.getByText(name, { exact: true }).first().waitFor()
const link = (page, name) => page.getByRole('link', { name, exact: true }).first()

async function login(page, username) {
  await page.getByLabel('Логін').fill(username)
  await page.getByLabel('Пароль', { exact: true }).fill(password)
  await page.getByRole('button', { name: 'Увійти', exact: true }).click()
}

async function axeCheck(page, label) {
  await page.evaluate(axe.source)
  const issues = await page.evaluate(async () => (await axe.run({
    runOnly: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'],
  })).violations.map((item) => ({ id: item.id, nodes: item.nodes.map((node) => node.target) })))
  assert.deepEqual(issues, [], label)
  report.push(label + ' · axe 0 violations')
}

async function student(width, suffix) {
  const page = await browser.newPage({ viewport: { width, height: width < 500 ? 820 : 1000 }, reducedMotion: 'reduce' })
  await page.goto(base)
  await login(page, 'demo-daryna')
  await link(page, 'Портфоліо').click()
  await link(page, 'Мої рейтингові бали').focus()
  await page.keyboard.press('Enter')
  await heading(page, 'Мої рейтингові бали')
  await page.locator('.rating-total strong').filter({ hasText: '342,50' }).waitFor()
  await heading(page, 'Академічний профіль')
  await heading(page, 'Академічна динаміка')
  assert.equal(await page.locator('.rank-table').count(), 0)
  assert.equal(await page.getByText('Марта Синиця', { exact: true }).count(), 0)
  assert.equal(await page.locator('.rating-directions meter').first().evaluate((el) => getComputedStyle(el).animationName), 'none')
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true)
  await page.locator('.rating-entry summary').filter({ hasText: 'Чернетка' }).click()
  await snap(page, 'student-rating-' + suffix)
  await axeCheck(page, 'Chrome student ' + width)
  await page.getByRole('button', { name: '2025/26', exact: true }).click()
  await text(page, 'Немає рейтингового бала')
  await page.getByRole('button', { name: '2024/25', exact: true }).click()
  await page.locator('.rating-total strong').filter({ hasText: '15,00' }).waitFor()
  await link(page, 'До портфоліо').click()
  await heading(page, 'Портфоліо')
  await page.close()
}

try {
  assert.equal((await ready(base + '/api/health/', server)).version, '0.5.0')
  browser = await chromium.launch({ executablePath: process.env.POSTUP_QA_CHROME || 'C:/Program Files/Google/Chrome/Application/chrome.exe' })
  report.push(browser.version() + ' · loopback API 0.5.0 with fresh SQLite')
  await student(390, 'mobile')
  await student(1280, 'desktop')

  desktop = spawn(process.env.POSTUP_QA_EXE || resolve('src-tauri/target/x86_64-pc-windows-msvc/release/postup.exe'), [], {
    windowsHide: true, env: { ...process.env, WEBVIEW2_USER_DATA_FOLDER: resolve(output, 'webview-' + randomUUID()),
      WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS: '--remote-debugging-port=19505 --remote-debugging-address=127.0.0.1' },
  })
  const engine = await ready(debugging + '/json/version', desktop)
  native = await chromium.connectOverCDP(debugging)
  teacher = native.contexts()[0].pages()[0]
  report.push('Native WebView2 · ' + engine.Browser)
  await login(teacher, 'demo-teacher')
  await link(teacher, 'Рейтинг').focus()
  await teacher.keyboard.press('Enter')
  await heading(teacher, 'Рейтинг досягнень')
  const firstRow = teacher.locator('tbody tr').first()
  await firstRow.getByText('242,50', { exact: true }).waitFor()
  assert.deepEqual(await teacher.locator('.rank-table tbody tr td:first-child').allTextContents(), ['1', '2', '2', '4', '—', '—'])
  await axeCheck(teacher, 'WebView2 ranking')
  await snap(teacher, 'teacher-ranking')
  await teacher.getByLabel('Порівняти з версією').selectOption('r2')
  await firstRow.getByText(/^217,50/).waitFor()
  await firstRow.getByText('-25,00', { exact: true }).waitFor()
  await snap(teacher, 'teacher-comparison')
  await teacher.getByRole('combobox', { name: /^Група/ }).selectOption({ label: 'Б · Олімпіадна підготовка' })
  await firstRow.getByText('57,50', { exact: true }).waitFor()
  await teacher.getByRole('combobox', { name: /^Група/ }).selectOption('')
  await teacher.getByRole('combobox', { name: /^Конкурс/ }).selectOption({ label: 'Олімпіада з інформатики' })
  await firstRow.getByText('80,00', { exact: true }).waitFor()
  await teacher.getByRole('combobox', { name: /^Конкурс/ }).selectOption('')
  await teacher.getByRole('combobox', { name: /^Напрям/ }).selectOption('research')
  await firstRow.getByText('82,50', { exact: true }).waitFor()
  await teacher.getByRole('combobox', { name: /^Напрям/ }).selectOption('')
  await link(teacher, 'Дарина Коваль').click()
  await heading(teacher, 'Дарина Коваль')
  await teacher.locator('.rating-total strong').filter({ hasText: '242,50' }).waitFor()
  const duplicate = teacher.locator('.rating-entry').filter({ hasText: 'Повтор того самого результату' })
  await duplicate.locator('summary').click()
  await duplicate.getByText(/320\.5000/).waitFor()
  await axeCheck(teacher, 'WebView2 explanation')
  await snap(teacher, 'teacher-explanation')
  await duplicate.getByRole('link', { name: 'Відкрити основний запис' }).click()
  await heading(teacher, 'Олімпіада з інформатики')
  await link(teacher, 'Назад').click()
  await heading(teacher, 'Дарина Коваль')
  await link(teacher, 'Назад до рейтингу').click()
  await firstRow.getByText(/^217,50/).waitFor()

  const admin = await browser.newPage({ viewport: { width: 1200, height: 850 } })
  await admin.goto(base + '/admin/')
  await admin.locator('#id_username').fill('demo-admin')
  await admin.locator('#id_password').fill(password)
  await admin.locator('input[type=submit]').click()
  await link(admin, 'Версії рейтингу').click()
  async function action(code, name) {
    await admin.getByRole('row').filter({ has: link(admin, code) }).getByRole('checkbox').check()
    await admin.locator('select[name=action]').selectOption(name)
    await admin.locator('button[name=index]').click()
  }
  await action('draft', 'preview_ranking')
  await text(admin, 'Перегляд правил draft')
  await snap(admin, 'admin-preview')
  await link(admin, 'Версії рейтингу').click()
  await action('draft', 'publish_ranking')
  await text(admin, 'Правила опубліковано.')
  await action('r2', 'activate_ranking')
  await text(admin, 'Змінено активну версію рейтингу.')
  await teacher.reload()
  await heading(teacher, 'Рейтинг досягнень')
  await firstRow.getByText('217,50', { exact: true }).waitFor()
  await teacher.getByRole('combobox', { name: /^Правила/ }).selectOption('r1')
  await firstRow.getByText('242,50', { exact: true }).waitFor()
  await teacher.getByRole('button', { name: 'Вийти', exact: true }).click()
  await teacher.getByLabel('Логін').waitFor()
  report.push('Passed keyboard navigation, group/contest/direction filters, ties, sources, rule preview/publication/activation')
  console.log(report.join('\n'))
} catch (error) {
  report.push(`${error.name} · ${error.message}`)
  if (teacher && !teacher.isClosed()) await snap(teacher, 'native-diagnostic').catch(() => {})
  throw error
} finally {
  writeFileSync(resolve(output, 'qa-results.txt'), report.join('\n') + '\n')
  await native?.close()
  desktop?.kill()
  await browser?.close()
  server.kill()
}
