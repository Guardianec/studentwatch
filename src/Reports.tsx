import { useEffect, useState, type ReactNode } from 'react'
import { ArrowLeft, Download, Printer } from 'lucide-react'
import { ApiFailure, api, desktop, saveFile, type Group } from './api'
import { Planning, type Facts } from './Planning'
import ReportAnalysis from './ReportAnalysis'
import { detailRoute, RouteLink, useNavigation } from './navigation'
import { currentYear, GroupFilter, YearFilter } from './PortfolioResults'
import { academicDate, apiQuery, type Catalogue } from './portfolio'
import { ErrorNotice, useAction, useResource } from './ui'

type Version = { code: string; title: string }
type Report = {
  report_analysis?: boolean
  facts?: Facts
  year: number; period: string; generated: string; digest: string; csv: string; filters: Record<string, string>
  version: Version | null; versions: Version[]; metrics: { key: string; label: string; count: number | null; definition: string }[]
  states: { key: string; label: string }[]; groups: { name: string; states: Record<string, number>; total: number }[]
  months: { month: string; records: number | null; confirmed: number | null }[]; undated: number
  categories: { name: string; records: number; confirmed: number }[]
  students: { name: string; records: number; shares: number; confirmed: number; rating: string | null }[]
  rows: { id: string; student: string; contest: string; track: string; date: string | null; result: string;
    open_shares?: number; participation: string; shares: number; confirmed: boolean; rating: string | null }[]
}

const format = new Intl.NumberFormat('uk-UA', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
const monthLabel = new Intl.DateTimeFormat('uk-UA', { month: 'short', timeZone: 'UTC' })
const points = (value: string | null) => value === null ? '—' : format.format(Number(value))

function ReportBody({ report, route, group, analysis }: { report: Report; route: string; group?: number; analysis?: ReactNode }) {
  const max = Math.max(1, ...report.months.map((month) => month.records ?? 0))
  return <article className="report-body" aria-labelledby="report-title">
    <header className="report-heading">
      <h1 id="report-title" tabIndex={-1}>Академічний звіт</h1>
      <p>{report.period}</p>
      <dl className="report-scope">{['Група', 'Конкурс', 'Участь', 'Правила рейтингу'].map((key) => <div key={key}><dt>{key}</dt><dd>{report.filters[key]}</dd></div>)}</dl>
      <p className="hint">Стан даних на {report.generated}</p>
    </header>
    <dl className="report-summary" aria-label="Підсумки звіту">{report.metrics.map((metric) => <div key={metric.key}>
      <dt>{metric.label}</dt><dd data-metric={metric.key} id={'report-metric-' + metric.key} tabIndex={-1}>{metric.count ?? '—'}</dd>
    </div>)}</dl>
    {analysis}
    {!report.rows.length && <p className="empty">У вибраному обсязі немає досягнень. Спробуйте змінити рік, групу або фільтр.</p>}
    {!report.version && <p className="hint">Рейтингові бали з’являться після активації правил або вибору опублікованої версії.</p>}
    <section className="report-section" aria-labelledby="report-review-title">
      <h2 id="report-review-title" tabIndex={-1}>Стан групових подань</h2>
      {report.groups.length ? <div className="report-table-wrap" tabIndex={0} role="region" aria-label="Подання за групами">
        <table className="report-table report-review-table"><colgroup><col /><col span={8} /></colgroup>
          <thead><tr><th scope="col">Група</th>
          {report.states.map(({ key, label }) => <th scope="col" className="report-number" key={key}>{label}</th>)}
          <th scope="col" className="report-number">Усі подання</th></tr></thead>
          <tbody>{report.groups.map((item, index) => <tr key={index}><th scope="row">{item.name}</th>
            {report.states.map(({ key }) => <td key={key} className="report-number">{item.states[key]}</td>)}
            <td className="report-number">{item.total}</td></tr>)}</tbody></table>
      </div> : <p className="hint">Доступних груп немає.</p>}
    </section>
    <div className="report-distributions">
      <section className="report-section" aria-labelledby="report-months-title">
        <h2 id="report-months-title">Досягнення за датою події</h2>
        <p className="hint">Дати з чинних записів. Поза календарем або без дати · {report.undated}.</p>
        <ul className="report-months" aria-label="Досягнення за місяцями">{report.months.map((month) => <li key={month.month}>
          <span>{monthLabel.format(new Date(month.month + '-01T00:00:00Z'))}</span>
          {month.records === null ? <span className="hint report-gap">Немає записів</span> : <>
            <meter min={0} max={max} value={month.records} aria-hidden="true" />
            <span>{month.records} <small className="hint">({month.confirmed} підтв.)</small></span>
          </>}
        </li>)}</ul>
      </section>
      <section className="report-section" aria-labelledby="report-categories-title">
        <h2 id="report-categories-title">Напрями за довідником</h2>
        {report.categories.length ? <table className="report-table"><thead><tr><th scope="col">Напрям</th>
          <th scope="col" className="report-number">Досягнень</th><th scope="col" className="report-number">Підтверджених</th></tr></thead>
          <tbody>{report.categories.map((item) => <tr key={item.name}><th scope="row">{item.name}</th>
            <td className="report-number">{item.records}</td><td className="report-number">{item.confirmed}</td></tr>)}</tbody>
        </table> : <p className="hint">Для цього обсягу немає записів за напрямами.</p>}
      </section>
    </div>
    <section className="report-section" aria-labelledby="report-students-title">
      <h2 id="report-students-title">Підсумки учнів</h2>
      <p className="hint">Риска означає, що рейтингового бала немає.</p>
      {report.students.length ? <table className="report-table"><thead><tr><th scope="col">Учень</th><th scope="col" className="report-number">Досягнень</th>
        <th scope="col" className="report-number">Групових подань</th><th scope="col" className="report-number">Підтверджених</th>
        <th scope="col" className="report-number">Рейтинговий бал</th></tr></thead>
        <tbody>{report.students.map((item, index) => <tr key={index}><th scope="row">{item.name}</th>
          <td className="report-number">{item.records}</td><td className="report-number">{item.shares}</td>
          <td className="report-number">{item.confirmed}</td><td className="report-number">{points(item.rating)}</td></tr>)}</tbody>
      </table> : <p className="hint">Учасників у вибраному обсязі немає.</p>}
    </section>
    <section className="report-section" aria-labelledby="report-sources-title">
      <h2 id="report-sources-title">Відомість джерел</h2>
      {report.rows.length ? <table className="report-table report-sources">
        <colgroup><col /><col /><col /><col /><col /><col /></colgroup><thead>
        <tr className="report-paper-only"><th colSpan={6}>{report.period} · {report.filters['Група']} · {report.version?.code ?? 'Без рейтингової шкали'}</th></tr>
        <tr><th scope="col">Учень і джерело</th><th scope="col">Дата події</th><th scope="col">Результат</th>
          <th scope="col" className="report-number">Подань</th><th scope="col" className="report-source-state">Підтвердження</th>
          <th scope="col" className="report-number">Внесок</th></tr></thead>
        <tbody>{report.rows.map((item) => <tr key={item.id}>
          <th scope="row"><span className="report-source-name">{item.student}</span>
            <RouteLink className="text-link" to={detailRoute('/achievements/' + item.id, route, group)}>{item.contest}</RouteLink>
            {item.track && <small>{item.track}</small>}<small className="report-paper-only">{item.id}</small></th>
          <td>{item.date ? academicDate(item.date) : '—'}</td><td>{item.result}<small>{item.participation}</small></td>
          <td className="report-number">{item.shares}{analysis && item.open_shares ? <small>У черзі {item.open_shares}</small> : null}</td><td>{item.confirmed ? 'Чинне' : 'Немає чинного'}</td>
          <td className="report-number">{points(item.rating)}</td>
        </tr>)}</tbody></table> : <p className="hint">Відомість порожня.</p>}
    </section>
    <section className="report-section report-definitions" aria-labelledby="report-definitions-title">
      <h2 id="report-definitions-title">Як читати звіт</h2>
      <p className="hint">Навчальний рік береться з самого запису. Досягнення без року залишаються в бібліотеці. Відхилені записи, уточнення та записи на перевірці є частиною обсягу подань.</p>
      <dl>{report.metrics.map((metric) => <div key={metric.key}><dt>{metric.label}</dt><dd>{metric.definition}</dd></div>)}</dl>
    </section>
  </article>
}

export default function TeacherReports({ groups }: { groups: Group[] }) {
  const { params, route, update } = useNavigation()
  const [preview, setPreview] = useState(false)
  const [versions, rememberVersions] = useState<Version[]>([])
  const [message, setMessage] = useState('')
  const action = useAction()
  const year = params.get('year') || String(currentYear)
  const group = params.get('group') ?? ''
  const competition = params.get('competition') ?? ''
  const participation = params.get('participation') ?? ''
  const selectedVersion = params.get('version') ?? ''
  const path = apiQuery('/api/teacher/reports/', { year, group, competition, participation, version: selectedVersion })
  const report = useResource<Report>(path, '', true)
  const catalogue = useResource<Catalogue>('/api/catalogue/')
  const data = report.data
  useEffect(() => { if (data) rememberVersions(data.versions) }, [data])
  useEffect(() => { if (preview) document.getElementById('report-title')?.focus() }, [preview])

  function change(key: string, value: string) {
    setMessage('')
    action.clearError()
    update({ [key]: value })
  }

  function output(kind: 'csv' | 'print') {
    if (!data) return
    void action.run(async () => {
      setMessage('')
      const fresh = await api<Report>(path)
      if (window.location.hash !== '#' + route) return
      if (fresh.digest !== data.digest) {
        report.replace(() => fresh)
        throw new ApiFailure('report_changed', 'Дані змінилися. Перегляньте оновлений звіт і повторіть дію.')
      }
      if (kind === 'csv') {
        saveFile(new Blob([data.csv], { type: 'text/csv;charset=utf-8' }), `postup-report-${data.year}.csv`)
        setMessage('CSV підготовлено до завантаження.')
      } else {
        window.print()
      }
    })
  }

  return <div className={'academic-page report-page' + (preview ? ' report-preview' : '')}>
    <div className="report-controls">
      {preview ? <div className="report-preview-bar"><button className="control" onClick={() => setPreview(false)} disabled={action.busy}>
        <ArrowLeft size={16} aria-hidden="true" /> До звіту</button><span>Перегляд перед друком</span>
        <button className="control primary" onClick={() => output('print')} disabled={!data || action.busy}>
          <Printer size={17} aria-hidden="true" /> Друкувати</button></div> : <>
        <header className="page-heading"><h1>Звіти</h1><p>Зведення за навчальний рік і посилання на досягнення в обраному обсязі.</p></header>
        <fieldset className="form report-filters" disabled={action.busy} aria-label="Фільтри звіту">
          <YearFilter required value={year} change={(value) => change('year', value)} />
          <GroupFilter groups={groups} value={group} change={(value) => change('group', value)} />
          <label>Конкурс <select value={competition} onChange={(event) => change('competition', event.target.value)}>
            <option value="">Усі конкурси</option>{catalogue.data?.categories.flatMap((item) => item.competitions).map((item) =>
              <option value={item.id} key={item.id}>{item.name}</option>)}
          </select></label>
          <label>Участь <select value={participation} onChange={(event) => change('participation', event.target.value)}>
            <option value="">Усі види</option><option value="solo">Індивідуальна</option><option value="team">Командна</option>
          </select></label>
          <label>Правила <select value={selectedVersion} onChange={(event) => change('version', event.target.value)}>
            <option value="">Активні правила</option>{versions.map((item) => <option value={item.code} key={item.code}>{item.code} · {item.title}</option>)}
          </select></label>
        </fieldset>
        <div className="actions report-actions">
          <button className="control primary" disabled={!data || action.busy} onClick={() => output('csv')}><Download size={17} aria-hidden="true" /> Експортувати CSV</button>
          <button className="control" disabled={!data || action.busy} onClick={() => setPreview(true)}><Printer size={17} aria-hidden="true" /> Вигляд для друку</button>
          {message && <span role="status">{message}</span>}
        </div>
      </>}
      <ErrorNotice error={report.error ?? catalogue.error ?? action.error} retry={report.error ? report.refresh : undefined} />
      {report.error && <RouteLink className="text-link" to="/reports">Скинути фільтри звіту</RouteLink>}
      {report.loading && !data && <p role="status">Формуємо звіт…</p>}
    </div>
    {data && <ReportBody report={data} route={route} group={Number(group) || undefined}
      analysis={!preview && desktop && data.report_analysis &&
        (data.facts ? <details className="report-section report-analysis ai-surface" key={path + data.digest}>
          <summary>Локальний аналіз звіту</summary>
          {data.facts.records[0] ? <Planning scope="report" query={path.split('?')[1] ?? ''} facts={data.facts} digest={data.digest}
            changed={() => { setMessage('Звіт змінився. Після оновлення повторіть аналіз.'); report.refresh() }} />
            : <p>У цьому зрізі немає досягнень для аналізу.</p>}
        </details> : <ReportAnalysis key={path + data.digest} query={path.split('?')[1] ?? ''} digest={data.digest}
          metrics={data.metrics} changed={() => { setMessage('Звіт змінився. Після оновлення повторіть аналіз.'); report.refresh() }} />)} />}
  </div>
}
