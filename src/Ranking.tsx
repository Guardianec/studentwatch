import { ArrowLeft, ArrowUpRight, ChevronRight, Scale } from 'lucide-react'
import { useEffect, useState } from 'react'
import { academicYear, type Group } from './api'
import { backRoute, detailRoute, RouteLink, useNavigation } from './navigation'
import { PageButtons } from './PortfolioResults'
import { academicDate, apiQuery, statuses, type PageInfo } from './portfolio'
import { ErrorNotice, useResource } from './ui'

type Version = { code: string; title: string; published_at: string }
type RankingOptions = {
  version: Version | null; versions: Version[]; active: string | null; groups: Group[]
  year: number; years: number[]; directions: Record<string, string>; competitions: { id: number; name: string }[]
  levels: { name: string; base: number }[]; outcomes: { name: string; factor: number }[]
}
type RatingRow = {
  id: number; name: string; total: string | null; rank: number | null; count: number; excluded: number
  compare: { total: string | null; rank: number | null; change: string | null } | null
}
type RankingList = RankingOptions & PageInfo & { rows: RatingRow[]; teams: number; ranked: number; alternative: Version | null }
type Entry = {
  id: string; date: string | null; year: number | null; contest: string | null; stage: string | null
  participation: 'solo' | 'team'; reason: string; amount: string | null; raw: string | null
  base?: number; factor?: number; level?: string; outcome?: string; replaces?: string
  groups: { id: number; name: string; status: keyof typeof statuses; eligible: boolean }[]
  original: { competition: string; season: string; stage: string; section: string; kind: string
    award: string; placement: string; score: string | null }
}
type PersonRating = RankingOptions & {
  student: string; count: number; total: string | null; entries: Entry[]
  directions_profile: { name: string; total: string | null; count: number; share: number; levels: string[] }[]
  timeline: { year: number; total: string | null; count: number }[]; timeline_kind: 'reconstructed'
}

const reasons: Record<string, string> = {
  counted: 'Зараховано', draft: 'Чернетка', stale: 'Потрібне актуальне підтвердження',
  unconfirmed: 'Немає підтвердження в обраному обсязі', materials: 'Нові матеріали очікують перегляду',
  year_missing: 'Навчальний рік не вказано', year_mismatch: 'Рік запису відрізняється від року циклу в правилах',
  unmapped_event: 'Конкурс, етап або вид участі не зіставлено', unmapped_section: 'Секцію не зіставлено',
  unmapped_result: 'Нагороду або місце не зіставлено', unlinked_team: 'Спільний командний результат ще не пов’язано',
  team_mismatch: 'Спільний результат команди потребує узгодження', conflicting: 'Результати цього етапу суперечать один одному',
  duplicate: 'Повтор того самого результату', cycle_max: 'У цьому циклі й треку зараховано сильніший результат',
}
const number = new Intl.NumberFormat('uk-UA', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
const score = (value: string | null) => value === null ? '—' : number.format(Number(value))
const signed = (value: string | null) => value && Number(value) > 0 ? '+' + score(value) : score(value)
const description = 'Індекс описує зафіксовані досягнення за вибраними правилами. Інтелект і потенціал учня лежать поза цим вимірюванням.'

function ScopeFields({ data, teacher, compare }: { data: RankingOptions; teacher: boolean; compare: boolean }) {
  const { params, update } = useNavigation()
  const change = (name: string, value: string) => update({ [name]: value, page: '' })
  return <div className="form ranking-filters" aria-label="Обсяг рейтингу" role="group">
    {data.version && <label>Навчальний рік <select value={params.get('year') ?? data.year} onChange={(event) => change('year', event.target.value)}>
      {data.years.map((year) => <option key={year} value={year}>{academicYear(year)}</option>)}
    </select></label>}
    {teacher && data.version && <label>Група <select value={params.get('group') ?? ''} onChange={(event) => change('group', event.target.value)}>
      <option value="">Усі доступні групи</option>{data.groups.map((group) => <option key={group.id} value={group.id}>{group.name}</option>)}
    </select></label>}
    {teacher && data.versions.length > 0 && <label>Правила <select value={params.get('version') ?? ''}
      onChange={(event) => update({ version: event.target.value, direction: '', competition: '', page: '', compare: '' })}>
      <option value="">{data.active ? 'Активні · ' + data.active : 'Оберіть опубліковані правила'}</option>
      {data.versions.map((version) => <option key={version.code} value={version.code}>{version.code} · {version.title}</option>)}
    </select></label>}
    {teacher && data.version && <>
      <label>Конкурс <select value={params.get('competition') ?? ''} onChange={(event) => change('competition', event.target.value)}>
        <option value="">Усі конкурси</option>{data.competitions.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select></label>
      <label>Напрям <select value={params.get('direction') ?? ''} onChange={(event) => change('direction', event.target.value)}>
        <option value="">Усі напрями</option>{Object.entries(data.directions).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
      </select></label>
      {compare && data.versions.length > 1 && <label>Порівняти з версією <select value={params.get('compare') ?? ''}
        onChange={(event) => change('compare', event.target.value)}>
        <option value="">Без порівняння</option>{data.versions.filter((item) => item.code !== data.version?.code)
          .map((item) => <option key={item.code} value={item.code}>{item.code} · {item.title}</option>)}
      </select></label>}
    </>}
  </div>
}

function Method({ data }: { data: RankingOptions }) {
  if (!data.version) return null
  return <details className="ranking-method">
    <summary><Scale size={17} aria-hidden="true" /> Як розраховано бал <span>{data.version.code}</span></summary>
    <div className="method-body">
      <p><strong>{data.version.title}</strong> · опубліковано {academicDate(data.version.published_at.slice(0, 10))}</p>
      <p>Базові бали етапу × частка за результат. З кожного циклу й треку береться один найбільший внесок. Рівні підсумки мають спільне місце.</p>
      <div className="method-scales">
        <dl>{data.levels.map(({ name, base }) => <div key={name}><dt>{name}</dt><dd>{base}</dd></div>)}</dl>
        <dl>{data.outcomes.map(({ name, factor }) => <div key={name}><dt>{name}</dt><dd>{factor}%</dd></div>)}</dl>
      </div>
      <p className="hint">{description}</p>
    </div>
  </details>
}

function rankingQuery(params: URLSearchParams, page: boolean) {
  const names = ['year', 'group', 'version', 'competition', 'direction', ...(page ? ['compare', 'page'] : [])]
  return Object.fromEntries(names.map((name) => [name, params.get(name) ?? '']))
}

function useScopeOptions(data: RankingOptions | undefined, loading: boolean) {
  const [previous, remember] = useState<RankingOptions>()
  useEffect(() => { if (data) remember(data) }, [data])
  return data ?? (loading ? previous : undefined)
}

export function TeacherRanking() {
  const { params, route, update } = useNavigation()
  const resource = useResource<RankingList>(apiQuery('/api/teacher/ranking/', rankingQuery(params, true)), '', true)
  const data = resource.data
  const options = useScopeOptions(data, resource.loading)
  function detail(id: number) {
    const context = new URLSearchParams(rankingQuery(params, false))
    for (const [key, value] of [...context]) if (!value) context.delete(key)
    if (data?.year) context.set('year', String(data.year))
    context.set('from', route)
    return '/ranking/' + id + '?' + context
  }
  return <div className="academic-page ranking-page">
    <header className="page-heading"><h1>Рейтинг досягнень</h1><p>Підтверджені результати учнів у доступних вам групах.</p></header>
    {options && <ScopeFields data={options} teacher compare />}
    <ErrorNotice error={resource.error} retry={resource.refresh} />
    {resource.error && <RouteLink className="text-link" to="/ranking">Скинути фільтри рейтингу</RouteLink>}
    {resource.loading && !data && <p role="status">Завантажуємо рейтинг…</p>}
    {data && !data.version && <p className="empty">Активуйте правила в адмініструванні або оберіть опубліковану версію.</p>}
    {data?.version && <>
      <div className="ranking-scope" role="status">
        <span><strong>{academicYear(data.year)}</strong> навчальний рік</span>
        <span>З балом <strong>{data.ranked} з {data.total}</strong></span>
        <span>Зараховано командних результатів <strong>{data.teams}</strong></span>
      </div>
      {data.rows.length ? <>
        <div className="ranking-table-wrap" tabIndex={0} role="region" aria-label="Таблиця рейтингу">
          <table className="rank-table">
            <caption>Позиції за правилами {data.version.code}{data.alternative && ' · порівняння з ' + data.alternative.code}</caption>
            <thead><tr><th scope="col" className="rank-num">Місце</th><th scope="col">Учень</th>
              <th scope="col" className="rank-num">Бали</th>
              {data.alternative && <><th scope="col" className="rank-num">Бали {data.alternative.code}</th><th scope="col" className="rank-num">Різниця</th></>}
            </tr></thead>
            <tbody>{data.rows.map((row) => <tr key={row.id}>
              <td className="rank-num">{row.rank ?? '—'}</td>
              <th scope="row"><RouteLink className="rank-person" to={detail(row.id)}>{row.name}<ChevronRight size={15} aria-hidden="true" /></RouteLink>
                <span className="hint rank-row-note">{row.count ? 'Внесків · ' + row.count : 'Без рейтингового бала'}
                  {row.excluded > 0 && ' · Виключено ' + row.excluded}</span></th>
              <td className="rank-num rank-score">{score(row.total)}</td>
              {row.compare && <><td className="rank-num">{score(row.compare.total)}
                {row.compare.rank !== null && <span className="hint rank-row-note">Місце {row.compare.rank}</span>}</td>
                <td className="rank-num">{signed(row.compare.change)}</td></>}
            </tr>)}</tbody>
          </table>
        </div>
        {!data.ranked && <p className="hint">У цьому обсязі поки немає результатів, що мають рейтинговий бал.</p>}
        <PageButtons data={data} move={(page) => update({ page: String(page) })} />
      </> : <p className="empty">За вибраних умов учнів немає.</p>}
      <Method data={data} />
    </>}
  </div>
}

function LedgerEntry({ entry, source }: { entry: Entry; source: (id: string) => string }) {
  const { original } = entry
  return <li id={'contribution-' + entry.id}>
    <details className="rating-entry">
      <summary><span><strong>{entry.contest || original.competition || 'Досягнення без назви'}</strong>
        <small>{[entry.stage || original.stage, original.section, entry.date && academicDate(entry.date)].filter(Boolean).join(' · ')}</small>
      </span><span className="entry-value">{entry.amount ? score(entry.amount) : reasons[entry.reason]}</span></summary>
      <div className="entry-detail">
        <dl><div><dt>Оригінальний результат</dt><dd>{[original.award, original.placement, original.score && `Бал протоколу ${original.score}`]
          .filter(Boolean).join(' · ') || (original.kind === 'participated' ? 'Участь' : 'Не вказано')}</dd></div>
          {original.season && <div><dt>Цикл</dt><dd>{original.season}</dd></div>}
          {entry.participation === 'team' && <div><dt>Участь</dt><dd>Командна</dd></div>}
          {entry.raw !== null && <div><dt>За шкалою</dt><dd>{entry.level} · {entry.outcome} · {entry.base} × {entry.factor}% = {score(entry.raw)}</dd></div>}
          <div><dt>Рішення рейтингу</dt><dd>{reasons[entry.reason]}</dd></div>
          {entry.groups.length > 0 && <div><dt>Подання</dt><dd>{entry.groups.map((group) => <span key={group.id}>
            {group.name} · {statuses[group.status]}{group.eligible ? ' · актуальне' : ''}</span>)}</dd></div>}
        </dl>
        <div className="actions">
          <RouteLink className="text-link" to={source(entry.id)}>Відкрити досягнення <ArrowUpRight size={15} aria-hidden="true" /></RouteLink>
          {entry.replaces && <RouteLink className="text-link" to={source(entry.replaces)}>
            {entry.reason === 'duplicate' ? 'Відкрити основний запис' : 'Відкрити зарахований етап'}
          </RouteLink>}
        </div>
      </div>
    </details>
  </li>
}

export function RatingProfile({ id }: { id?: number }) {
  const { params, route, update } = useNavigation()
  const path = id ? '/api/teacher/ranking/' + id + '/' : '/api/portfolio/ranking/'
  const resource = useResource<PersonRating>(apiQuery(path, id ? rankingQuery(params, false) : { year: params.get('year') ?? '' }), '', true)
  const data = resource.data
  const options = useScopeOptions(data, resource.loading)
  const group = Number(params.get('group')) || undefined
  const source = (recordId: string) => detailRoute((id ? '/achievements/' : '/portfolio/') + recordId, route, id ? group : undefined)
  return <article className={id ? 'academic-page ranking-page' : 'ranking-page'}>
    <RouteLink className="back-link" to={backRoute(params, id ? '/ranking' : '/portfolio')}><ArrowLeft size={16} aria-hidden="true" />
      {id && !backRoute(params, '/ranking').startsWith('/students/') ? 'Назад до рейтингу' : 'До портфоліо'}</RouteLink>
    <header className="page-heading"><h1>{id ? data?.student ?? 'Рейтинг учня' : 'Мої рейтингові бали'}</h1>
      <p>{id ? 'Персональна відомість досягнень' : 'Як мої результати враховано за активними правилами'}</p></header>
    <ErrorNotice error={resource.error} retry={resource.refresh} />
    {resource.loading && !data && <p role="status">Завантажуємо відомість…</p>}
    {options && <ScopeFields data={options} teacher={Boolean(id)} compare={false} />}
    {data && !data.version && <p className="empty">Активної версії правил ще немає.</p>}
    {data?.version && <>
      <div className="rating-total" role="status">
        <div><span>{academicYear(data.year)} · {data.version.code}</span><p>{data.total === null ? 'Немає рейтингового бала' : 'Рейтинговий бал'}</p></div>
        {data.total !== null && <strong>{score(data.total)}</strong>}
      </div>
      <div className="rating-columns">
        <section className="rating-ledger" aria-labelledby="rating-ledger-heading">
          <h2 id="rating-ledger-heading">Відомість внесків</h2>
          <p className="hint">Розгорніть результат, щоб звірити внесок, підставу та джерело.</p>
          {data.entries.length ? <ul className="rating-entries">{data.entries.map((entry) => <LedgerEntry key={entry.id}
            entry={entry} source={source} />)}</ul>
            : <p className="empty">За вибраних умов записів немає.</p>}
          {data.count > 0 && <p className="ledger-total"><span>Сума внесків · {data.count}</span><strong>{score(data.total)}</strong></p>}
        </section>
        <div className="rating-aside">
          <section aria-labelledby="rating-directions-heading"><h2 id="rating-directions-heading">Академічний профіль</h2>
            <p className="hint">Внесок за напрямами · {academicYear(data.year)}</p>
            <ul className="rating-directions">{data.directions_profile.map((item) => <li key={item.name}>
              <span>{item.name}</span><strong>{item.total === null ? '—' : score(item.total)}</strong>
              {item.total !== null ? <><meter key={data.year + '/' + item.total} min={0} max={100} value={item.share}
                aria-label={item.name + ' · частка балів'} />
                <small>{item.levels.join(' · ')}</small></> : <small>Немає зарахованих внесків</small>}
            </li>)}</ul>
          </section>
          <section aria-labelledby="rating-timeline-heading"><h2 id="rating-timeline-heading">Академічна динаміка</h2>
            <p className="hint">Реконструкція за чинними підтвердженнями і правилами {data.version.code}. Історичних знімків рейтингу поки немає.</p>
            <ol className="rating-years">{data.timeline.map((item) => <li key={item.year}>
              <button className="text-link" aria-current={data.year === item.year ? 'true' : undefined}
                onClick={() => update({ year: String(item.year) })}>{academicYear(item.year)}</button>
              <span>{item.total === null ? 'Немає бала' : score(item.total)}</span>
            </li>)}</ol>
          </section>
        </div>
      </div>
      <Method data={data} />
    </>}
  </article>
}
