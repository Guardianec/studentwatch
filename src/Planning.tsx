import { useEffect, useRef, useState } from 'react'
import { invoke } from '@tauri-apps/api/core'
import { ArrowRight, Sparkles } from 'lucide-react'
import { analysisMessages, models, preferredModel, type Setup } from './LocalAnalysis'
import { RouteLink } from './navigation'

import { decision, reviewRisk, topics, type Facts } from './decision'
export type { Facts } from './decision'
type Method = { value: number; mae: number }
export type Projection = Method & {
  month: string; low: number; high: number; checks: number
  equal?: Method; methods: Record<string, Method>
}

const months = new Intl.DateTimeFormat('uk-UA', { month: 'long', year: 'numeric', timeZone: 'UTC' })
const methodNames: Record<string, string> = {
  last: 'Останній місяць', recent: 'Медіана трьох місяців', trend: 'Стійкий тренд', alternating: 'Повтор двох місяців',
}

export function Outlook({ rows, capacity }: { rows: Projection[]; capacity: number }) {
  const [selected, select] = useState(0)
  const point = rows[selected]
  if (!point) return <p className="hint">Для прогнозу потрібні вісім повних місяців без прихованих значень. Пропуски залишаємо невідомими.</p>
  const scale = Math.max(1, capacity, ...rows.map(row => row.high))
  const pct = (value: number) => value / scale * 100 + '%'
  const balance = capacity - point.high
  return <div className="outlook">
    <p>Підтверджені записи за повний місяць. Оберіть місяць, щоб перевірити запас.</p>
    {rows.map((row, i) => <button type="button" className="outlook-row" key={row.month} aria-pressed={selected === i} onClick={() => select(i)}>
      <span>{months.format(new Date(row.month))}</span>
      <span>{row.low}–{row.high} · орієнтир {row.value}</span>
      <span className="outlook-track" aria-hidden="true">
        <span style={{ left: pct(row.low), width: pct(row.high - row.low) }} />
        <b style={{ left: pct(row.value) }} /><i style={{ left: pct(capacity) }} />
      </span>
    </button>)}
    <p>Вертикальна риска позначає ліміт ({capacity}). {balance < 0 ? <>За верхньою межею бракуватиме місця ще для <b>{-balance}</b> записів.</>
      : <>Запас за верхньою межею — <b>{balance}</b>.</>}</p>
    <details className="outlook-methods"><summary>Як перевіряли прогноз · {point.checks} перевірок</summary>
      <p>На кожній попередній даті доступні лише дані до неї. Менші попередні похибки дають методу більшу вагу.</p>
      <table><thead><tr><th>Метод</th><th>Орієнтир</th><th>Середня абсолютна похибка</th></tr></thead>
        <tbody>{Object.entries(point.methods).map(([key, value]) => <tr key={key}>
          <td>{methodNames[key]}</td><td>{value.value}</td><td>{value.mae}</td></tr>)}
          {point.equal && <tr><th>Рівні ваги</th><td>{point.equal.value}</td><td>{point.equal.mae}</td></tr>}
          <tr><th>Поєднання</th><td>{point.value}</td><td>{point.mae}</td></tr></tbody></table>
      <p>Межі враховують найбільше минуле відхилення поєднаного прогнозу на такій відстані. Вибірка мала, фактичний результат може вийти за ці межі.</p>
    </details>
  </div>
}

const labels: Record<string, string> = {
  season_records: 'Підтверджено за навчальний рік', thirty_day_windows: 'Три останні періоди по 30 днів від давнішого',
  interests_without_records: 'Зазначені напрями без підтверджень', monthly_records: 'Підтверджені записи за вісім місяців',
  recent_vs_previous: 'Попередні три місяці й останні три', current_month: 'Поточний місяць', next_month: 'Наступний місяць',
  following_month: 'Через два місяці', records: 'Досягнення', confirmed: 'Підтверджено', without_confirmation: 'Без чинного підтвердження',
  shares: 'Подання до груп', extra_shares: 'Подання понад кількість записів', multi_group_records: 'Записи в кількох групах',
  teams: 'Командні результати', team_participations: 'Участі в командах', unlinked_team: 'Командні записи без зв’язку',
  undated: 'Поза часовим рядом', review_queue: 'На перевірці · уточнення · нові матеріали · повторна перевірка',
  already_confirmed_open: 'Відкриті подання вже підтверджених записів',
  first_confirmation_candidates: 'Записи в черзі без жодного підтвердження',
  closed_shares: 'Чинні й відхилені подання',
}
const goals = {
  student: { bridge: 'Поєднати інтерес і досвід', depth: 'Поглибити практику', access: 'Знайти простий старт' },
  group: { reserve: 'План навантаження', access: 'Розширити участь', bridge: 'Об’єднати напрями' },
  report: { confirmation: 'Підтвердження записів', submissions: 'Подання до груп', teams: 'Командна участь' },
}

function Fact({ name, values, group }: { name: string; values: Facts[string]; group: boolean }) {
  const numbers = values.map(v => v ?? '—')
  if (topics[name]) return <span>{topics[name]} · {values[0] ? 'зазначено в інтересах' : 'без видимого збігу інтересів'} · {group ? 'учасників' : 'записів'} {numbers[1]}</span>
  if (name.endsWith('_month')) return <span>{labels[name]} · {numbers[0]}–{numbers[2]} · орієнтир {numbers[1]} · перевірок {numbers[3]}</span>
  return <span>{labels[name]} · <b>{numbers.join(' / ')}</b></span>
}

declare const __POSTUP_STUDIO__: boolean
type Lab = {
  keys: string[]
  labels: [string, string]
  priority: string
  product: string
  material: {scene: string; a: string; b: string}
}

function Example({ lab }: {lab: Lab}) {
  const [hidden, hide] = useState(false)
  return <section className="lab-example" aria-label="Навчальний приклад">
    <div className="lab-heading"><span>Вигаданий приклад ШІ</span>
      <button type="button" className="control" aria-expanded={!hidden} aria-controls="lab-second" onClick={() => hide(!hidden)}>
        {hidden ? 'Показати Б' : 'Сховати Б'}
      </button>
    </div>
    <h4>{lab.material.scene}</h4>
    <div className="lab-pair">
      {lab.labels.map((label, i) => <div key={label} id={i ? 'lab-second' : undefined} hidden={i === 1 && hidden}>
        <strong>{i ? 'Б' : 'А'} · {label}</strong>
        <p>{i ? lab.material.b : lab.material.a}</p>
      </div>)}
    </div>
    <p className="hint">Це матеріал для проби. Він не описує реальних учнів, подій або вимог каталогу.</p>
  </section>
}

export type Brief = {
  digest: string; choices: number[]; cached: boolean; warm: boolean; passes: { accepted: boolean }[]
  advice: { lab?: Lab; evidence: string; finding: string; caveat: string; action: string; check: string; fallback: string; picks: { why: string }[] }
}

export function Planning({ scope, query, digest, facts, capacity, changeCapacity, changed, candidates = [], onResult }: {
  scope: string; query: string; digest: string; facts: Facts; capacity?: number; changeCapacity?: (n: number) => void
  changed: () => void; candidates?: { id: number; title: string; reason: string; conditions: string; source: string; deadline: string }[]; onResult?: (result?: Brief) => void
}) {
  const kind = scope === 'report' ? 'report' : scope.startsWith('group/') ? 'group' : 'student'
  const [goal, setGoal] = useState(Object.keys(goals[kind])[0])
  const [limit, setLimit] = useState(5)
  const [model, setModel] = useState<number>()
  const [setup, setSetup] = useState<Setup>()
  const [notice, setNotice] = useState('')
  const [elapsed, setElapsed] = useState(0)
  const running = useRef(false)
  const [busy, setBusy] = useState(false)
  const [retry, setRetry] = useState(0)
  const [result, setResult] = useState<Brief>()
  const advice = result?.advice
  const lab = advice?.lab
  const queue = facts.review_queue?.reduce<number>((n, v) => n + (v ?? 0), 0) ?? 0
  const budget = kind === 'report' ? limit : capacity
  const rule = decision(scope, facts, goal, budget, query)
  const insufficient = rule.blocked || (__POSTUP_STUDIO__ && kind !== 'report'
    && !Object.entries(facts).some(([key, values]) => topics[key] && values.some(v => v && v > 0)))
  const source = kind === 'report' ? 'report-review-title' :
    advice?.evidence.endsWith('_month') ? 'insights-plan' :
    advice && (advice.evidence === 'interests_without_records' || (topics[advice.evidence] && facts[advice.evidence][0] && !facts[advice.evidence][1])) ? 'insights-interests' : 'insights-evidence'
  const available = models.map((_, i) => setup?.runtime === 'ready' && !setup.blocks[i] && ['ready', 'installed'].includes(setup.models[i]))

  function reset(value?: Brief) {
    setResult(value)
    onResult?.(value)
    setNotice('')
  }

  useEffect(() => {
    let active = true
    invoke<Setup>('analysis_status').then(value => {
      if (!active) return
      setSetup(value)
      setModel(preferredModel(value))
    }, reason => {
      if (active) setNotice(analysisMessages[String(reason)] ?? 'Не вдалося перевірити модель.')
    })
    return () => { active = false }
  }, [retry])

  useEffect(() => () => {
    if (running.current) {
      running.current = false
      void invoke('analysis_cancel').catch(() => {})
    }
  }, [])

  async function run() {
    if (running.current || insufficient) return
    running.current = true
    const start = performance.now()
    setElapsed(0)
    const timer = window.setInterval(() => setElapsed(Math.floor((performance.now() - start) / 1000)), 1000)
    reset()
    setBusy(true)
    try {
      const answer = await invoke<Brief>('local_brief', { modelIndex: model, task: { scope, query, digest, goal, capacity: budget ?? null } })
      if (!running.current) return
      if (answer.digest !== digest) throw 'report_changed'
      if (!facts[answer.advice.evidence] || answer.choices.some(id => !candidates.some(c => c.id === id))) throw 'invalid'
      const sample = answer.advice.lab
      if (__POSTUP_STUDIO__ && (!sample || sample.keys.some(k => !facts[k]) || !sample.keys.includes(answer.advice.evidence))) throw 'invalid'
      const risk = reviewRisk(sample ? { ...answer.advice, action: [sample.material.a, sample.material.b].join(' ') } : answer.advice)
      if (risk) {
        setNotice('Варіант ШІ приховано через можливий ризик — ' + risk + '. Скористайтеся планом за правилами або змініть модель.')
        return
      }
      reset(answer)
    } catch (error) {
      if (!running.current) return
      if (error === 'report_changed' || error === 'forbidden') changed()
      setNotice(error === 'forbidden' ? 'Доступ змінився. Перевірте вхід.' : error === 'report_changed' ? 'Джерела змінилися. Оновлюємо дані.' : error === 'cancelled' ? 'Аналіз скасовано.'
        : error === 'invalid' ? 'Зразок не пройшов перевірку змісту, формату чи джерел. Залишився план за правилами. Спробуйте іншу модель.'
          : error === 'empty' ? 'Замало видимих даних для плану.' : analysisMessages[String(error)] ?? 'Не вдалося отримати план.')
    } finally {
      clearInterval(timer)
      running.current = false
      setElapsed((performance.now() - start) / 1000)
      setBusy(false)
    }
  }

  return <section className="ai-surface planning">
    <h3><Sparkles size={18} aria-hidden="true" /> План на тиждень</h3>
    <div className="form planning-controls">
      <label>Мета<select value={goal} disabled={busy} onChange={e => { setGoal(e.target.value); reset() }}>
        {Object.entries(goals[kind]).map(([code, title]) => <option key={code} value={code}>{title}</option>)}
      </select></label>
      {budget !== undefined && <label>{kind === 'report' ? 'Подань на тиждень' : 'Ліміт записів на місяць'}
        <input type="number" min={1} max={10000} defaultValue={budget} disabled={busy}
          onBlur={e => { e.target.value = String(budget) }} onChange={e => {
          const n = Math.min(10000, Math.max(1, Math.floor(Number(e.target.value))))
          if (e.target.value && Number(e.target.value) !== n) e.target.value = String(n)
          if (changeCapacity) changeCapacity(n)
          else setLimit(n)
          reset()
        }} /></label>}
      {available.some(Boolean) && <label>Локальна модель<select disabled={busy} value={model ?? ''} onChange={e => { setModel(Number(e.target.value)); reset() }}>
        {models.map((m, i) => available[i] && <option key={m.label} value={i}>{m.label}</option>)}
      </select></label>}
    </div>
    {kind === 'report' && <div className="planning-ledger">
      <p><b>{facts.confirmed[0]} із {facts.records[0]}</b> записів підтверджено · у кількох групах {facts.multi_group_records[0]}</p>
      <p>У черзі <b>{queue}</b> подань. Із них <b>{facts.already_confirmed_open[0]}</b> стосуються записів, які вже підтвердили в іншій групі.</p>
      <p>Перше підтвердження можливе для <b>{facts.first_confirmation_candidates[0]}</b> записів із цієї черги.</p>
      {queue > 0 && <p>На один перегляд кожного подання потрібно <b>{Math.ceil(queue / limit)} тиж.</b> без нових надходжень. Після першого тижня залишиться <b>{Math.max(0, queue - limit)}</b>.</p>}
    </div>}
    <div className="planning-ledger rule-plan">
      <b>За правилами · без ШІ</b>
      {rule.keys.map(key => <p key={key}><Fact name={key} values={facts[key]} group={kind === 'group'} /></p>)}
      <p>{rule.why}</p>
      <p><b>Спробуйте</b> · {rule.action}</p>
      <p><b>Перевірка</b> · {rule.check}</p>
    </div>
    <details className="planning-data"><summary>Що побачить модель</summary>
      {__POSTUP_STUDIO__ ? <p>Модель отримує тип вправи й, за наявності, назви напрямів і формат із закритого переліку. Нижче показані джерела рішення застосунку. Самі підсумки, імена, назви карток та вільний текст не передаються моделі.</p> : <p>Лише числові підсумки, обрана мета{budget !== undefined && ', ліміт'}{candidates.length > 0 && ' й ознаки доступних карток (' + candidates.length + ')'}.
        Імена, назви подій і тексти профілів залишаються поза запитом. Риска означає відсутність відкритих даних.</p>}
      <ul>{Object.entries(facts).map(([key, values]) => <li key={key}><Fact name={key} values={values} group={kind === 'group'} /></li>)}</ul>
    </details>
    {insufficient ? <p role="status">Для цієї мети замало даних. Генерацію вимкнено.</p> : model !== undefined ? <div className="actions">
      <button className="control primary" disabled={busy} onClick={() => void run()}>{busy ? 'Аналізуємо…' : result ? 'Повторити аналіз' : 'Створити план'} <ArrowRight size={16} aria-hidden="true" /></button>
      {busy && <button className="control" onClick={() => void invoke('analysis_cancel').catch(() => {})}>Скасувати</button>}
    </div> : setup || notice ? <div className="actions">
      <RouteLink className="text-link" to="/settings">Налаштувати модель</RouteLink>
      <button className="control" onClick={() => { reset(); setSetup(undefined); setRetry(x => x + 1) }}>Перевірити доступність</button>
    </div> : <p role="status">Шукаємо встановлені моделі…</p>}
    {setup && !available.some(Boolean) && <p role="status">Сумісна модель недоступна. Джерела й розрахунки відкриті.</p>}
    {busy && <p role="status">Звіряємо джерела й будуємо план на цьому ПК. Перший запуск може тривати понад хвилину. <span aria-hidden="true">{elapsed} с.</span>{!__POSTUP_STUDIO__ && model === 2 && ' Розширений режим передбачає повторний розгляд.'}</p>}
    {notice && <p role="status">{notice}</p>}
    {advice && result && <div className="planning-result">
      <p role="status">{models[model!].label} · {result.cached ? 'з кешу' : result.warm ? 'повторна генерація' : 'новий аналіз'} · {elapsed.toFixed(1)} с
        {!lab && !result.cached && model === 2 && (result.passes.filter(p => p.accepted).length === 2 ? ' · два проходи' : ' · один дійсний варіант')}</p>
      {lab ? <>
        <h4>{lab.product}</h4>
        <p>{lab.priority}</p>
      </> : <><h4>Пропозиція ШІ для обговорення</h4>
      <p className="hint">Зіставте з планом за правилами. Згадка про інтерес не доводить досвід. Жодних змін у записах не внесено.</p><p>{advice.finding}</p></>}
      <div className="planning-source">
        {(lab?.keys ?? [advice.evidence]).map(k => <p key={k}><Fact name={k} values={facts[k]} group={kind === 'group'} /></p>)}
        <button className="text-link" onClick={() => {
          const target = document.getElementById('report-metric-' + advice.evidence) ?? document.getElementById(source)
          target?.scrollIntoView({ block: 'center' })
          target?.focus({ preventScroll: true })
        }}>Звірити джерела</button>
      </div>
      {lab && <Example lab={lab} key={lab.material.scene + goal} />}
      {lab && <h4>Як провести пробу · за правилами</h4>}
      <p><b>Запитання для перевірки</b><br />{advice.caveat}</p>
      <ol>{[['Цього тижня', advice.action], ['На наступній зустрічі', advice.check], ['Якщо не спрацює', advice.fallback]].map(([title, body]) =>
        <li key={title}><b>{title}</b><p>{body}</p></li>)}</ol>
      {result.choices.map((id, i) => {
        const item = candidates.find(c => c.id === id)!
        return <div key={id} className="planning-source"><b>{item.title}</b>
          <p>За карткою · {item.reason} · {item.conditions}</p>
          <p>{item.source} · до {new Date(item.deadline).toLocaleDateString('uk-UA', {timeZone: 'UTC'})}</p>
          <p>{lab ? 'Підстава добору' : 'Припущення моделі'} · {advice.picks[i].why}</p></div>
      })}
      <p className="hint">{lab ? 'Приклад запропонувала модель. Показники, спосіб перевірки й добір карток визначено за правилами. Змін до записів не внесено.' : 'Посилання веде до видимого показника. Воно не підтверджує увесь текст.'} Уточніть умови, ресурси та згоду перед застосуванням.</p>
    </div>}
  </section>
}
