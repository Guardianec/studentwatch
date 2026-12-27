import { useEffect, useState } from 'react'
import { invoke } from '@tauri-apps/api/core'
import { Sparkles } from 'lucide-react'
import { activityAiEnabled, analysisMessages, models, type Setup } from './LocalAnalysis'
import { RouteLink } from './navigation'

const aspects = {
  confirmation: { label: 'Підтвердження записів', limit: 'Підсумок охоплює чинні підтвердження у вибраних групах.' },
  submissions: { label: 'Подання до груп', limit: 'Один запис може мати кілька групових подань. Звірте їх у відомості джерел.' },
  teams: { label: 'Командна участь', limit: 'Показник охоплює пов’язані командні результати та підтверджені участі.' },
}

const observations: Record<string, string> = {
  none_confirmed: 'У цьому зрізі немає записів із чинним підтвердженням.',
  all_confirmed: 'Усі досягнення у цьому зрізі мають чинне підтвердження.',
  some_confirmed: 'Частина досягнень у цьому зрізі має чинне підтвердження.',
  one_per_record: 'Кожне досягнення має по одному груповому поданню в цьому зрізі.',
  multiple_for_some: 'Принаймні одне досягнення має кілька групових подань у цьому зрізі.',
  no_linked_teams: 'У цьому зрізі немає пов’язаних командних результатів із підтвердженою участю.',
  linked_teams: 'У цьому зрізі є пов’язані командні результати з підтвердженою участю.',
}

type Aspect = keyof typeof aspects
type Metric = { key: string; label: string; count: number | null }
type Result = {
  digest: string; cached: boolean; generated_at: number; checked_at: number
  claim: { observation: string; evidence_ids: [string, string]; values: [number, number] }
}

const time = new Intl.DateTimeFormat('uk-UA', { dateStyle: 'short', timeStyle: 'medium' })

export default function ReportAnalysis({ query, digest, metrics, changed }: {
  query: string; digest: string; metrics: Metric[]; changed: () => void
}) {
  const empty = !metrics.find((metric) => metric.key === 'records')?.count
  const [opened, setOpened] = useState(false)
  const [aspect, setAspect] = useState<Aspect>('confirmation')
  const [model, setModel] = useState<number>()
  const [setup, setSetup] = useState<Setup>()
  const [setupError, setSetupError] = useState('')
  const [retry, setRetry] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [result, setResult] = useState<Result>()
  const available = setup?.models.map((status, index) =>
    setup.runtime === 'ready' && !setup.blocks[index] && (status === 'ready' || status === 'installed'))

  useEffect(() => {
    if (!opened || empty) return
    let active = true
    invoke<Setup>('analysis_status').then((value) => {
      if (!active) return
      setSetup(value)
      const ready = value.models.findIndex((status, index) =>
        value.runtime === 'ready' && !value.blocks[index] && (status === 'ready' || status === 'installed'))
      setModel(ready < 0 ? undefined : ready)
    }, (reason) => {
      if (active) setSetupError(analysisMessages[String(reason)] ?? 'Не вдалося перевірити локальну модель.')
    })
    return () => { active = false }
  }, [opened, empty, retry])

  function recheck() {
    setSetup(undefined)
    setSetupError('')
    setResult(undefined)
    setRetry((value) => value + 1)
  }

  async function run() {
    if (model === undefined) return
    setBusy(true)
    setError('')
    setResult(undefined)
    try {
      const next = await invoke<Result>('report_analysis', { query, digest, aspect, modelIndex: model })
      if (next.digest !== digest) {
        changed()
        return
      }
      setResult(next)
    } catch (reason) {
      if (reason === 'report_changed') changed()
      else if (reason === 'invalid') setError('Відповідь моделі не підтверджено підсумками звіту. Повторіть аналіз або перегляньте звіт.')
      else setError(analysisMessages[String(reason)] ?? 'Не вдалося завершити аналіз. Повторіть спробу.')
    } finally {
      setBusy(false)
    }
  }

  const verified = result && observations[result.claim.observation]
  return <details className={'report-section report-analysis' + (activityAiEnabled ? ' ai-surface' : '')} onToggle={(event) => {
    if (event.currentTarget.open) setOpened(true)
  }}>
    <summary>{activityAiEnabled && <Sparkles size={18} aria-hidden="true" />} Локальний аналіз звіту</summary>
    {empty ? <p className="hint">У цьому зрізі немає досягнень для аналізу.</p> : <>
      <p className="hint">Аналіз використовує підсумки вибраного зрізу. Джерела залишаються у звіті.</p>
      {!setup && !setupError && opened && <p role="status">Перевіряємо локальну модель…</p>}
      {setupError && <p role="alert">{setupError}</p>}
      {setup && (!available?.some(Boolean)) && <p role="status">{setup.runtime === 'ready'
        ? 'Підготуйте сумісну модель в налаштуваннях, щоб запустити аналіз.'
        : analysisMessages[setup.runtime] ?? 'Локальна модель недоступна.'}</p>}
      <div className="form report-analysis-options">
        <label>Аспект
          <select value={aspect} disabled={busy} onChange={(event) => {
            setAspect(event.target.value as Aspect)
            setResult(undefined)
            setError('')
          }}>
            {Object.entries(aspects).map(([value, item]) => <option key={value} value={value}>{item.label}</option>)}
          </select>
        </label>
        <label>Модель для аналізу
          <select value={model ?? ''} disabled={busy || !available?.some(Boolean)} onChange={(event) => {
            setModel(Number(event.target.value))
            setResult(undefined)
            setError('')
          }}>
            {model === undefined && <option value="">Оберіть сумісну модель</option>}
            {models.map((item, index) => <option key={item.label} value={index} disabled={!available?.[index]}>{item.label}</option>)}
          </select>
        </label>
      </div>
      <div className="actions">
        <button className="control primary" onClick={() => void run()} disabled={busy || model === undefined}>
          {result ? 'Перевірити повторно' : 'Запустити аналіз'}
        </button>
        <RouteLink className="text-link" to="/settings">Налаштування локальної моделі</RouteLink>
        {(setupError || (setup && !available?.some(Boolean))) && <button className="control" onClick={recheck}>Перевірити модель</button>}
      </div>
      {busy && <p role="status">Звіряємо джерела та обробляємо підсумки…</p>}
      {error && <p className="notice error" role="alert">{error}</p>}
      {result && verified && <div className="analysis-result">
        <strong role="status">{verified}</strong>
        <p className="hint">{result.cached ? 'З кешу · ' : 'Новий аналіз · '}звірено зі звітом {time.format(result.checked_at * 1000)}
          {result.cached && <> · створено {time.format(result.generated_at * 1000)}</>}</p>
        <h3>Джерела у підсумках звіту</h3>
        <dl className="report-evidence">
          {result.claim.evidence_ids.map((key, index) => <div key={key}>
            <dt><button className="text-link" onClick={() => document.getElementById('report-metric-' + key)?.focus()}>
              {metrics.find((metric) => metric.key === key)?.label}</button></dt>
            <dd>{result.claim.values[index]}</dd>
          </div>)}
        </dl>
        <p className="hint">{aspects[aspect].limit}</p>
      </div>}
    </>}
  </details>
}
