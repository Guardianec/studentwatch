import { useEffect, useState } from 'react'
import { invoke } from '@tauri-apps/api/core'
import { ArrowDown, ArrowUpRight, CalendarDays, Check, Compass, EyeOff, Sparkles } from 'lucide-react'
import { api } from './api'
import { Outlook, Planning, type Brief, type Facts, type Projection } from './Planning'
import { deepAnalysis, activityAiEnabled, analysisMessages, models, type Setup } from './LocalAnalysis'
import { detailRoute, RouteLink, useNavigation } from './navigation'
import { academicDate, apiQuery } from './portfolio'
import { ErrorNotice, useAction, useResource } from './ui'

declare const __POSTUP_STUDIO__: boolean
declare const __POSTUP_INSIGHTS__: boolean
export const insightsEnabled = __POSTUP_INSIGHTS__

type Opportunity = {
  id: number; title: string; format: string; deadline: string; starts_on: string; reason: string
  conditions: string; next_step: string; source: string; revision?: string; min_grade?: number; max_grade?: number; beginner: boolean; verified: boolean; available: boolean
  topics: string[]; audience: string
  stated_match: boolean; recorded_match: string | null
}
type Event = { id: string; group: number; date: string; title: string; theme: string }
type Theme = { name: string; count: number }
type BoardBase = { facts?: Facts; projections?: Projection[]; digest: string; focus_options: { id: string; name: string }[]; since: string; opportunities: Opportunity[]; candidates?: Opportunity[] }
type StudentBoard = BoardBase & { kind: 'student'; small: false; interests: string[]; gaps: string[]; themes: Theme[]; events: Event[] }
type GroupBoard = BoardBase & {
  kind: 'group'; small: false; themes: Theme[]; interests: string[]; coverage: string | null; series: { month: string; count: number | null }[]
  plan: { value: number; low: number; high: number; checks: number; mae: number; month: string } | null
}
type Board = StudentBoard | GroupBoard | { kind: 'group'; small: true; digest: string }
type Guide = { digest: string; steps: string[]; choices: number[]; cached: boolean }

const guideLabels: Record<string, [string, string]> = {
  evidence: ['Звірити підтверджені джерела', 'insights-evidence'],
  explore: ['Обговорити напрям без підтверджених записів', 'insights-gaps'],
  options: ['Розглянути умови можливостей', 'insights-options'],
  plan: ['Перевірити резерв для групової активності', 'insights-plan'],
}
const monthTitle = new Intl.DateTimeFormat('uk-UA', { month: 'long', year: 'numeric', timeZone: 'UTC' })

function toSection(id: string) {
  document.getElementById(id)?.focus()
}

function Themes({ themes, group }: { themes: Theme[]; group: boolean }) {
  const max = Math.max(...themes.map((item) => item.count), 1)
  return <section className="insight-chart" aria-label="Напрями підтверджених записів">
    <h3>Напрями</h3>
    {themes.length ? <ul className="insight-bars">{themes.map((item) => <li key={item.name}>
      <div><span>{item.name}</span><strong>{item.count}</strong></div>
      <meter min={0} max={max} value={item.count} aria-hidden="true" />
    </li>)}</ul> : <p className="hint">Поки немає напрямів, які можна показати.</p>}
    {themes.length > 0 && <p className="hint">{group ? 'Учні з підтвердженими записами. Напрями можуть перетинатися.' : 'Кількість чинних підтверджених записів за напрямом.'}</p>}
  </section>
}

function Timeline({ events }: { events: Event[] }) {
  const { route } = useNavigation()
  if (!events.length) return <p className="hint">За цей період немає підтверджених записів із датою.</p>
  return <ol className="insight-timeline">{events.map((item) => <li key={item.id}>
    <time dateTime={item.date}>{academicDate(item.date)}</time>
    <div><RouteLink className="text-link" to={detailRoute('/achievements/' + item.id, route, item.group)}>{item.title}</RouteLink>
      <span className="hint">{item.theme}</span></div>
  </li>)}</ol>
}

function Monthly({ series }: { series: GroupBoard['series'] }) {
  const max = Math.max(1, ...series.map((point) => point.count ?? 0))
  const month = new Intl.DateTimeFormat('uk-UA', { month: 'short', timeZone: 'UTC' })
  return <>
    <ul className="insight-months" aria-label="Підтверджені записи за повними місяцями">
      {series.map((point) => <li key={point.month}>
        <strong>{point.count ?? '—'}</strong>
        <div className="insight-month-bar">{point.count !== null &&
          <meter min={0} max={max} value={point.count} aria-hidden="true" />}</div>
        <span title={monthTitle.format(new Date(point.month))}>{month.format(new Date(point.month))}</span>
      </li>)}
    </ul>
    <p className="hint">Риска означає пропуск або прихований зріз. Відлік охоплює лише повні місяці.</p>
    <details><summary>Таблиця місячних даних</summary>
      <table className="report-table"><thead><tr><th scope="col">Місяць</th><th scope="col">Підтверджені записи</th></tr></thead>
        <tbody>{series.map((point) => <tr key={point.month}>
          <th scope="row">{monthTitle.format(new Date(point.month))}</th><td>{point.count ?? 'Немає доступних даних'}</td>
        </tr>)}</tbody>
      </table>
    </details>
  </>
}

function OpportunityCard({ item, dismiss, selectedByAi }: { item: Opportunity; dismiss: () => void; selectedByAi: boolean }) {
  return <article className={'insight-opportunity' + (selectedByAi ? ' insight-opportunity-ai' : '')}>
    <p className="insight-opportunity-type"><Compass size={17} aria-hidden="true" /> {item.format}
      {item.beginner && <span>Початковий рівень</span>}</p>
    <h3>{item.title}</h3>
    <p className="insight-reason">{item.reason}</p>
    <p><strong>Наступний крок.</strong> {item.next_step}</p>
    <p className="hint insight-date"><CalendarDays size={16} aria-hidden="true" /> До {academicDate(item.deadline)}</p>
    <details><summary>Джерело й умови</summary>
      <p>{item.source}</p>
      <p>{item.conditions} Початок {academicDate(item.starts_on)}</p>
      {item.stated_match && <button className="text-link insight-jump" onClick={() => toSection('insights-interests')}>Звірити зазначені інтереси</button>}
      {item.recorded_match && <button className="text-link insight-jump insight-match" onClick={() => toSection('insights-evidence')}>До підтвердженого напряму · {item.recorded_match}</button>}
    </details>
    <button className="text-link insight-dismiss" onClick={dismiss}><EyeOff size={16} aria-hidden="true" /> Не зараз<span className="sr-only"> {item.title}</span></button>
  </article>
}

function Catalogue({ refreshed }: { refreshed: () => void }) {
  const catalogue = useResource<{ items: Opportunity[] }>('/api/teacher/opportunities/', '', true)
  const action = useAction()
  const [search, setSearch] = useState('')
  const query = search.trim().toLocaleLowerCase('uk')
  const items = catalogue.data?.items.filter((item) => [item.title, item.format, ...item.topics].some((text) => text.toLocaleLowerCase('uk').includes(query)))
  return <>
    <ErrorNotice error={catalogue.error ?? action.error} retry={catalogue.error || action.error ? catalogue.refresh : undefined} />
    {catalogue.loading && !catalogue.data && <p role="status">Відкриваємо каталог…</p>}
    {activityAiEnabled && catalogue.data && <div className="form"><label>Пошук у каталозі <input type="search" value={search}
      onChange={(event) => setSearch(event.target.value)} /></label><p className="hint">Карток {items?.length} із {catalogue.data.items.length}</p></div>}
    <ul className="insight-catalogue">{items?.map((item) => <li key={item.id}>
      <div><strong>{item.title}</strong><p className="hint">{item.source} · до {academicDate(item.deadline)}</p>
        <p className="hint">{item.audience === 'group' ? 'Для групи' : 'Для учня'} · {item.format} · {item.topics.join(', ')}
          {(item.min_grade || item.max_grade) && ` · класи ${item.min_grade ?? 1}–${item.max_grade ?? 12}`}
          {item.beginner && ' · для початківців'}{!item.available && ' · набір закрито'}</p>
        <p className="hint">Початок {academicDate(item.starts_on)} · {item.conditions}</p>
        <p>{item.next_step}</p></div>
      <button className="control" disabled={action.busy} onClick={() => void action.run(async () => {
        const next = await api<Opportunity>('/api/teacher/opportunities/' + item.id + '/verify/', 'POST', { verified: !item.verified, revision: item.revision })
        catalogue.replace((previous) => ({ items: (previous?.items ?? []).map((row) => row.id === item.id ? next : row) }))
        refreshed()
      })}>{item.verified ? 'Відкликати перевірку' : 'Підтвердити'}<span className="sr-only"> {item.title}</span></button>
    </li>)}</ul>
    {catalogue.data?.items.length === 0 && <p className="hint">Карток ще немає. Попросіть адміністратора додати активність, потім перевірте її умови тут.</p>}
    {query && items?.length === 0 && <p className="hint">За цим пошуком карток немає.</p>}
  </>
}

function BoardView({ data, focus, onFocus, scope, refresh }: {
  data: StudentBoard | GroupBoard; focus: string; onFocus: (value: string) => void; scope: string; refresh: () => void
}) {
  const [selection, clearSelection] = useState(0)
  const [brief, setBrief] = useState<Brief>()
  const [capacity, setCapacity] = useState(data.projections?.[0]?.value || 10)
  const [dismissed, setDismissed] = useState<number[]>([])
  const [catalogue, setCatalogue] = useState(false)
  const [guidance, setGuidance] = useState<Guide>()
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState('')
  const [setup, setSetup] = useState<Setup>()
  const [checking, setChecking] = useState(false)
  const [check, setCheck] = useState(0)
  const [selectedModel, setSelectedModel] = useState<number>()
  const candidates = data.candidates ?? []
  const readyModels = models.map((_, index) => setup?.runtime === 'ready' && !setup.blocks[index]
    && ['ready', 'installed'].includes(setup.models[index]))
  const picks = deepAnalysis ? brief?.choices : guidance?.choices
  const chosen = activityAiEnabled && picks?.length ? picks.flatMap((id) => candidates.filter((item) => item.id === id)) : undefined
  const visible = (chosen ?? data.opportunities).filter((item) => !dismissed.includes(item.id))

  useEffect(() => {
    if (deepAnalysis || !activityAiEnabled || candidates.length < 2) return
    let active = true
    setChecking(true)
    invoke<Setup>('analysis_status').then((value) => {
      if (!active) return
      setSetup(value)
      const index = value.models.findIndex((state, i) => i < models.length && value.runtime === 'ready'
        && !value.blocks[i] && ['ready', 'installed'].includes(state))
      setSelectedModel(index < 0 ? undefined : index)
      setChecking(false)
    }, (reason) => {
      if (!active) return
      setNotice(analysisMessages[String(reason)] ?? 'Підготуй модель у налаштуваннях або переглянь звичайний добір.')
      setChecking(false)
    })
    return () => { active = false }
  }, [candidates.length, check])

  async function guide() {
    setBusy(true)
    setNotice('')
    setGuidance(undefined)
    try {
      let modelIndex = selectedModel
      if (!activityAiEnabled) {
        const status = await invoke<Setup>('analysis_status')
        modelIndex = status.models.findIndex((value, index) =>
          status.runtime === 'ready' && !status.blocks[index] && (value === 'ready' || value === 'installed'))
        if (modelIndex < 0) throw status.runtime === 'ready' ? 'model_missing' : status.runtime
      }
      if (modelIndex === undefined) throw 'model_missing'
      const result = await invoke<Guide>('insight_guidance', { scope, focus, digest: data.digest, modelIndex, rankActivities: activityAiEnabled })
      if (result.digest !== data.digest) throw 'report_changed'
      if (activityAiEnabled && (result.choices.length !== Math.min(candidates.length, 3)
        || new Set(result.choices).size !== result.choices.length || result.choices.some((id) => !candidates.some((item) => item.id === id)))) throw 'invalid'
      setGuidance(result)
    } catch (reason) {
      if (reason === 'report_changed') refresh()
      if (reason === 'empty') setNotice('Для цього зрізу замало варіантів для добору моделлю.')
      else if (reason === 'invalid') setNotice(activityAiEnabled ? 'Вибір моделі не пройшов перевірку. Показано добір за правилами.'
        : 'Порядок від моделі не пройшов звірку. Скористайтеся джерелами в огляді.')
      else setNotice(analysisMessages[String(reason)] ?? 'Локальний підказувач недоступний. Огляд і можливості залишаються доступними.')
    } finally { setBusy(false) }
  }

  return <>
    <div className="insight-sheet">
      <section className="insight-story">
        <header><h2>{data.kind === 'student' ? 'Навчальна траєкторія' : 'Пульс групи'}</h2>
          <p className="hint">Підтверджені джерела від {academicDate(data.since)}</p></header>
        {data.kind === 'student' ? <>
          <div className="insight-reading">
            <h3>Що простежується</h3>
            <p>{data.themes.length ? <>У підтверджених записах є {data.themes.map((item) => item.name.toLocaleLowerCase('uk')).join(', ')}.</>
              : 'Поки замало підтверджених записів для висновку про напрями досвіду.'}</p>
            <div id="insights-interests" tabIndex={-1}>
              <h3>Що учень зазначив</h3>
              {data.interests.length ? <ul className="insight-tags" aria-label="Інтереси з профілю">
                {data.interests.map((value, index) => <li key={index}>{value}</li>)}
              </ul> : <p>У профілі ще немає зазначених інтересів.</p>}
            </div>
            <div id="insights-gaps" tabIndex={-1}>
              <h3>Де бракує даних</h3>
              <p>{data.gaps.length ? <>У цьому зрізі немає підтверджених записів за напрямами {data.gaps.join(', ').toLocaleLowerCase('uk')}.</>
                : 'Інтереси можна уточнити в розмові. Огляд охоплює лише датовані й доступні підтвердження.'}</p>
            </div>
          </div>
          <button className="text-link insight-jump" onClick={() => toSection('insights-evidence')}>До підтверджених джерел <ArrowDown size={16} aria-hidden="true" /></button>
        </> : <>
          <div className="insight-reading">
            <h3>Широта участі</h3><p>{data.coverage ? <>Підтверджені записи за період мають <strong>{data.coverage} учнів</strong>.</>
              : 'Покриття приховано, бо зріз може розкрити інформацію про невелику кількість учнів.'}</p>
            <h3>Що варто зіставити</h3>
            <p>{data.themes.length ? <>У достатньо широких зрізах видно напрями {data.themes.map((item) => item.name.toLocaleLowerCase('uk')).join(', ')}.</>
              : 'Тематичні зрізи поки недостатні для порівняння.'}</p>
            <div id="insights-interests" tabIndex={-1}>
              <h3>Спільні напрями з профілів</h3>
              <p>{data.interests.length ? data.interests.join(' · ') : 'Для цього зрізу спільні інтереси не показано.'}</p>
            </div>
          </div>
          <button className="text-link insight-jump" onClick={() => toSection('insights-evidence')}>До місячних даних <ArrowDown size={16} aria-hidden="true" /></button>
          <div className="insight-plan" id="insights-plan" tabIndex={-1}>
            <h3>{deepAnalysis ? 'Навантаження на три місяці' : 'Резерв на місяць'}</h3>
            {deepAnalysis ? <Outlook rows={data.projections ?? []} capacity={capacity} /> : data.plan ? <><p><strong>{data.plan.low}–{data.plan.high}</strong> підтверджених записів · орієнтир {data.plan.value} · {monthTitle.format(new Date(data.plan.month))}</p>
              <p className="hint">Базовий метод останнього місяця. Діапазон за найбільшою похибкою з {data.plan.checks} часових перевірок. Середня абсолютна похибка {data.plan.mae}.</p></>
              : <p className="hint">Недостатньо доступних послідовних місяців для прогнозу.</p>}
          </div>
        </>}
      </section>
      <section className="insight-action" id="insights-options" tabIndex={-1}>
        <header><h2>{data.kind === 'group' ? 'Що запропонувати групі' : 'Що можна спробувати далі'}</h2>
          <div className="form"><label>Уточнити напрям <select value={focus} onChange={(event) => onFocus(event.target.value)}>
            <option value="">Усі напрями</option>{data.focus_options.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select></label></div></header>
        {deepAnalysis && data.facts && <Planning key={selection} scope={scope} query={focus} facts={data.facts} digest={data.digest}
          capacity={data.projections?.length ? capacity : undefined} changeCapacity={setCapacity} changed={refresh}
          candidates={candidates} onResult={value => { setBrief(value); setDismissed([]) }} />}
        {!deepAnalysis && activityAiEnabled && <section className="ai-surface ai-activity" aria-labelledby="ai-activity-title">
          <h3 id="ai-activity-title"><Sparkles size={18} aria-hidden="true" /> Добір локальним ШІ</h3>
          {candidates.length >= 2 ? <>
            <p>Модель обирає до трьох карток із {candidates.length} перевірених можливостей у цьому зрізі.</p>
            {readyModels.some(Boolean) && <div className="ai-activity-controls form">
              <label>Локальна модель <select value={selectedModel ?? ''} disabled={busy} onChange={(event) => {
                setSelectedModel(Number(event.target.value)); setGuidance(undefined); setNotice('')
              }}>
                {models.map((model, index) => readyModels[index] && <option key={model.label} value={index}>{model.label}</option>)}
              </select></label>
              <button className="control primary" disabled={selectedModel === undefined || busy} onClick={() => void guide()}>
                <Sparkles size={16} aria-hidden="true" /> {busy ? 'Добираємо…' : guidance ? 'Повторити добір' : 'Дібрати активності'}</button>
            </div>}
            {!readyModels.some(Boolean) && !checking && <div className="actions">
              <RouteLink className="text-link" to="/settings">Налаштувати модель</RouteLink>
              <button className="text-link" onClick={() => { setNotice(''); setCheck((value) => value + 1) }}>Перевірити доступність</button>
            </div>}
            {checking && <p role="status">Перевіряємо доступні моделі…</p>}
            {busy && <p role="status">Модель добирає картки на цьому ПК. Звичайний добір уже доступний нижче.</p>}
            {!busy && !checking && !notice && !readyModels.some(Boolean) && <p role="status">{setup?.runtime === 'ready'
              ? 'Підготуй сумісну модель у налаштуваннях.' : 'Ollama недоступна. Можна користуватися добором за правилами.'}</p>}
          </> : <p>У цьому зрізі {candidates.length === 1 ? 'є лише одна доступна картка' : 'немає доступних карток'}.</p>}
          {notice && <p role="status">{notice}</p>}
        </section>}
        {activityAiEnabled && <div className={chosen ? 'ai-surface ai-selection-label' : 'insight-sort-source'}>
          {chosen ? <><p role="status"><Check size={16} aria-hidden="true" /> {__POSTUP_STUDIO__ ? 'Збіги з вправою за правилами' : 'Вибір локального ШІ'}{(brief ?? guidance)?.cached ? ' · з кешу' : ''}</p>
            <button className="text-link" onClick={() => { clearSelection(n => n + 1); setBrief(undefined); setDismissed([]); setGuidance(undefined); setNotice('') }}>Добір за правилами</button></> : <p>Добір за правилами</p>}
        </div>}
        {visible.length === 0 && <p className="hint">У цьому доборі немає видимих можливостей.</p>}
        {visible.slice(0, 1).map((item) => <OpportunityCard key={item.id} item={item} selectedByAi={Boolean(chosen)} dismiss={() => setDismissed([...dismissed, item.id])} />)}
        {visible.length > 1 && <details className="insight-more"><summary>Інші можливості · {visible.length - 1}</summary>
          {visible.slice(1).map((item) => <OpportunityCard key={item.id} item={item} selectedByAi={Boolean(chosen)} dismiss={() => setDismissed([...dismissed, item.id])} />)}
        </details>}
        {dismissed.length > 0 && <button className="text-link insight-dismiss" onClick={() => setDismissed([])}>Повернути приховані можливості</button>}
        <details className="insight-more" onToggle={(event) => setCatalogue(event.currentTarget.open)}>
          <summary>Перевірка каталогу</summary>{catalogue && <Catalogue refreshed={refresh} />}
        </details>
      </section>
    </div>
    <section className="insight-evidence" id="insights-evidence" tabIndex={-1}>
      <h2>{data.kind === 'student' ? 'Підтверджені події' : 'Динаміка підтверджених записів'}</h2>
      <div className="insight-evidence-grid">
        <div>{data.kind === 'student' ? <Timeline events={data.events} /> : <Monthly series={data.series} />}</div>
        <Themes themes={data.themes} group={data.kind === 'group'} />
      </div>
    </section>
    {!activityAiEnabled && <section className="insight-guide" aria-label="Локальний підказувач">
      <button className="control" onClick={() => void guide()} disabled={busy}>{busy ? 'Звіряємо сигнали…' : 'Підказати, з чого почати'}</button>
      {notice && <p className="hint" role="status">{notice}</p>}
      {guidance && <div className="insight-guide-result"><p role="status"><Check size={16} aria-hidden="true" /> Перевірений порядок{guidance.cached ? ' · з кешу' : ''}</p>
        <ol>{guidance.steps.map((code) => <li key={code}><button className="text-link insight-jump" onClick={() => toSection(guideLabels[code][1])}>
          {guideLabels[code][0]} <ArrowUpRight size={14} aria-hidden="true" /></button></li>)}</ol></div>}
    </section>}
  </>
}

export default function WorkspaceInsights({ kind, id }: { kind: 'student' | 'group'; id: number }) {
  const [focus, setFocus] = useState('')
  const scope = kind + '/' + id
  const resource = useResource<Board>(apiQuery('/api/teacher/insights/' + scope + '/', { focus }), '', true)
  const data = resource.data
  return <section className="workspace-insights" aria-label={kind === 'student' ? 'Доказовий огляд учня' : 'Аналітика групи'}>
    <ErrorNotice error={resource.error} retry={resource.refresh} />
    {resource.loading && !data && <p role="status">Збираємо підсумки з підтверджених джерел…</p>}
    {data?.small && <div className="insight-small"><h2>Пульс групи</h2><p>Для групи з менш ніж п’ятьма чинними учасниками аналітичні зрізи приховані.</p></div>}
    {data && !data.small && <BoardView key={scope + focus + data.digest} data={data} focus={focus} onFocus={setFocus}
      scope={scope} refresh={resource.refresh} />}
  </section>
}
