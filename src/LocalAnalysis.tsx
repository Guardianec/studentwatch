import { useEffect, useRef, useState } from 'react'
import { Channel, invoke } from '@tauri-apps/api/core'
import { Sparkles } from 'lucide-react'
import { RouteLink } from './navigation'

declare const __POSTUP_DEEP__: boolean
export const deepAnalysis = __POSTUP_DEEP__
declare const __POSTUP_ACTIVITY_AI__: boolean
export const activityAiEnabled = __POSTUP_ACTIVITY_AI__
declare const __POSTUP_STUDIO__: boolean
declare const __POSTUP_PILOT__: boolean
type ModelProfile = { tag: string; label: string; tier: string; download: string; bytes: number; ram: string; freeRam?: string; disk: string; ollama: string }
export const models: ModelProfile[] = [
  { tag: 'qwen3.5:2b-q4_K_M', label: 'Qwen3.5 2B · Q4_K_M', tier: '8 ГБ · компактна', download: '1,9 ГБ', bytes: 1_945_781_358, ram: '8 ГБ', freeRam: '3 ГБ', disk: '2,3 ГБ', ollama: '0.40.6' },
  { tag: 'qwen3.5:4b-q8_0', label: 'Qwen3.5 4B · Q8_0', tier: '16 ГБ + GPU', download: '5,2 ГБ', bytes: 5_200_000_000, ram: '16 ГБ', freeRam: '6 ГБ', disk: '5,6 ГБ', ollama: '0.40.6' },
  { tag: 'qwen3.5:9b-q4_K_M', label: 'Qwen3.5 9B · Q4_K_M', tier: '32 ГБ + 8–12 ГБ VRAM', download: '6,6 ГБ', bytes: 6_550_826_461, ram: '32 ГБ', freeRam: '8 ГБ', disk: '7 ГБ', ollama: '0.40.21' },
]

export const analysisMessages: Record<string, string> = {
  forbidden: 'Локальний аналіз доступний у кабінеті вчителя. Перевірте адресу сервера й увійдіть знову.',
  network: 'Немає зв’язку із сервером Поступу. Перевірте підключення й повторіть спробу.',
  runtime_missing: 'Ollama не знайдено. Встановіть його для свого облікового запису, потім повторіть перевірку.',
  runtime_unverified: 'Windows не підтвердила підпис Ollama Inc. Перевірте видавця або встановіть офіційний пакет.',
  memory: 'Для запуску бракує доступної оперативної пам’яті. Закрийте зайві програми або оберіть легшу модель.',
  runtime: 'Ollama не запустилася або зупинилася. Перевірте інсталяцію й повторіть.',
  source: 'Не вдалося відкрити джерело. Офіційна сторінка доступна за адресою ollama.com/download/windows.',
  storage: 'Немає доступу до папки аналізу. Перевірте права запису та місце на диску.',
  disk: 'Бракує місця на диску. Звільніть місце або оберіть легшу модель.',
  busy: 'Зачекайте завершення іншої операції аналізу.',
  model_missing: 'Модель недоступна. Перевірте її наявність в Ollama.',
  integrity: 'Перевірка походження або цілісності моделі не пройшла. Оберіть іншу модель або відновіть файл за інструкцією приймання.',
  already_installed: 'Модель уже знайдено. Оновіть стан і перевірте запуск.',
  download: 'Завантаження перервалося. Перевірте інтернет і місце на диску, потім повторіть.',
  timeout: 'Час очікування вичерпано. Спробуйте легшу модель або повторіть з’єднання.',
  invalid: 'Модель повернула відповідь, яку не вдалося звірити зі штучним звітом. Спробуйте ще раз.',
  inference: 'Ollama не змогла обробити запит. Закрийте зайві програми або оберіть легшу модель.',
  empty: 'У штучному звіті немає досягнень для аналізу. Оберіть зведення з даними.',
}

export type Setup = { ram_mib?: number; vram_mib?: number; runtime: string; models: ('ready' | 'installed' | 'missing' | 'invalid')[]; blocks: (string | null)[] }
export function preferredModel(setup: Setup) {
  const ram = setup.ram_mib ?? 0
  const tier = ram >= 30 * 1024 && (setup.vram_mib ?? 0) >= 7900 ? 2 : ram >= 15 * 1024 ? 1 : 0
  const order = tier === 2 ? [2, 1, 0] : tier === 1 ? [1, 0, 2] : [0, 1, 2]
  return order.find(i => setup.runtime === 'ready' && !setup.blocks[i] && ['ready', 'installed'].includes(setup.models[i]))
}

type Progress = { bytes: number; verifying: boolean }
type Observation = { records: number; confirmed: number; difference: number }

export default function LocalAnalysis() {
  const [choice, choose] = useState(0)
  const [empty, setEmpty] = useState(false)
  const [setup, setSetup] = useState<Setup>()
  const [task, setTask] = useState<'check' | 'download' | 'run'>('check')
  const [progress, setProgress] = useState<Progress>()
  const [confirm, setConfirm] = useState(false)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const [result, setResult] = useState<Observation>()
  const [busy, setBusy] = useState(true)
  const downloading = useRef(false)
  const model = models[choice]
  const available = setup?.models[choice]
  const block = setup?.blocks[choice]
  const runtimeReady = setup?.runtime === 'ready' && block !== 'runtime_old'
  const found = available === 'ready' || available === 'installed'
  const updateRuntime = `Для цієї моделі потрібна Ollama ${model.ollama} або новіша. Оновіть Ollama й повторіть перевірку.`

  function report(error: unknown) {
    if (error === 'runtime_old') {
      setError(updateRuntime)
      return
    }
    setError(analysisMessages[String(error)] ?? 'Не вдалося завершити дію. Повторіть спробу.')
  }

  async function refresh(initial = false) {
    setTask('check')
    setBusy(true)
    setError('')
    try {
      const next = await invoke<Setup>('analysis_status')
      setSetup(next)
      const reusable = preferredModel(next)
      if (initial && reusable !== undefined) choose(reusable)
    } catch (error) {
      setSetup(undefined)
      report(error)
    } finally {
      setBusy(false)
    }
  }

  useEffect(() => {
    void refresh(true)
    return () => {
      if (downloading.current) {
        downloading.current = false
        void invoke('analysis_cancel').catch(() => {})
      }
    }
  }, [])

  async function download() {
    setConfirm(false)
    setNotice('')
    setError('')
    setResult(undefined)
    setProgress(undefined)
    setTask('download')
    setBusy(true)
    downloading.current = true
    const channel = new Channel<Progress>()
    channel.onmessage = (update) => {
      if (downloading.current) setProgress(update)
      else void invoke('analysis_cancel').catch(() => {})
    }
    try {
      await invoke('analysis_download', { modelIndex: choice, progress: channel })
      setSetup(await invoke<Setup>('analysis_status'))
      setNotice('Модель завантажено. Перевірте запуск на штучному звіті.')
    } catch (error) {
      if (error === 'cancelled') setNotice('Завантаження скасовано. Його можна повторити.')
      else report(error)
    } finally {
      downloading.current = false
      setBusy(false)
    }
  }

  async function run() {
    setError('')
    setNotice('')
    setResult(undefined)
    setTask('run')
    setBusy(true)
    try {
      setResult(await invoke<Observation>('analysis_run', { modelIndex: choice, empty }))
    } catch (error) {
      report(error)
    } finally {
      setBusy(false)
    }
  }

  return <section className={'group-section analysis-setup' + (activityAiEnabled ? ' ai-surface' : '')} aria-labelledby="analysis-heading">
    <h2 id="analysis-heading">{activityAiEnabled && <Sparkles size={20} aria-hidden="true" />} Локальний аналіз</h2>
    <p>Перевірте модель на штучному звіті. У запит потрапляють лише загальна кількість досягнень і кількість підтверджених.</p>
    <ol className="analysis-steps">
      <li>
        <h3>Оберіть модель</h3>
        <div className="form">
          <label>Модель
            <select value={choice} disabled={busy || confirm} onChange={(event) => {
              choose(Number(event.target.value)); setResult(undefined); setNotice(''); setError('')
            }}>
              {models.map((item, index) => <option key={item.label} value={index}>
                {item.label} · {item.tier}
              </option>)}
            </select>
          </label>
        </div>
        <p><code>{model.tag}</code> · {found ? 'встановлено' : 'не готова'}</p>
        <p className="hint">Обсяг {model.download} · від {model.disk} вільного диска · орієнтир {model.ram} RAM.
          Для планування доступно {__POSTUP_STUDIO__ ? (choice === 2 ? '3072 токени' : '2048 токенів') : (choice === 2 ? '6144 токени й повторний аналіз' : '4096 токенів')}. Ollama автоматично розподіляє роботу між GPU й CPU.
          {setup?.ram_mib && <> На цьому ПК {Math.round(setup.ram_mib / 1024)} ГБ RAM{setup.vram_mib ? ' · ' + Math.round(setup.vram_mib / 1024) + ' ГБ VRAM NVIDIA' : ''}.</>}
          {model.freeRam && <> Для цього профілю Поступ перевіряє наявність {model.freeRam} доступної фізичної RAM.</>}</p>
        <button className="control" disabled={busy} onClick={() =>
          void invoke('analysis_open_source', { modelIndex: choice }).catch(report)}>Сторінка моделі й ліцензія</button>
      </li>
      <li>
        <h3>Підготуйте Ollama</h3>
        <p className="hint">Windows 10 22H2 або новіша, x64. Ollama від {model.ollama} і від 4 ГБ диска окремо від моделі.</p>
        {runtimeReady && <p>Ollama знайдено, підпис видавця підтверджено.</p>}
        {setup && !runtimeReady && <>
          <p>{block === 'runtime_old' ? updateRuntime : analysisMessages[setup.runtime]}</p>
          <p className="hint">Завантажте Windows-інсталятор, звірте видавця Ollama Inc. і запустіть файл. Після встановлення поверніться сюди.</p>
        </>}
        <div className="actions">
          {setup && !runtimeReady && <button className="control" disabled={busy}
            onClick={() => void invoke('analysis_open_source', { modelIndex: null }).catch(report)}>Відкрити офіційний інсталятор</button>}
          <button className="control" disabled={busy || confirm} onClick={() => void refresh()}>Перевірити встановлення</button>
        </div>
      </li>
      <li>
        <h3>Підготуйте модель і перевірте запуск</h3>
        {block === 'memory' && <p>{analysisMessages.memory}</p>}
        {available === 'installed' && <p>Є сумісна місцева модель. Поступ використає її без інтернету. Якщо сховища на різних дисках, може знадобитися місце для копії.</p>}
        {available === 'ready' && <p>Модель знайдено в сховищі Поступу. Цілісність буде звірено під час запуску.</p>}
        {available === 'invalid' && <p>Файл моделі неповний або оновився. Спробуйте завантажити модель знову.</p>}
        {__POSTUP_PILOT__ && !found && <p>Оберіть модель, яку вже встановлено на цьому ПК. План за правилами працює без Ollama.</p>}
        {!__POSTUP_PILOT__ && runtimeReady && !found && !confirm && <button className="control" disabled={busy || Boolean(block)}
          onClick={() => { setError(''); setNotice(''); setConfirm(true) }}>Підготувати завантаження</button>}
        {confirm && <div className="notice" role="group" aria-label="Підтвердження завантаження">
          <p>Завантажити {model.label} з Ollama? Потрібен інтернет, обсяг близько {model.download}.</p>
          <div className="actions">
            <button className="control primary" onClick={() => void download()}>Завантажити модель</button>
            <button className="control" onClick={() => setConfirm(false)}>Відмовитися</button>
          </div>
        </div>}
        {busy && task === 'download' && <div className="actions">
          {progress && !progress.verifying && <progress aria-label="Завантаження моделі" max={model.bytes}
            value={Math.min(progress.bytes, model.bytes)} />}
          {progress && !progress.verifying && <button className="control"
            onClick={() => void invoke('analysis_cancel').catch(report)}>Скасувати завантаження</button>}
        </div>}
        <div className="form">
          <label>Штучний звіт
            <select value={empty ? 'empty' : 'sample'} disabled={busy || confirm} onChange={(event) => {
              setEmpty(event.target.value === 'empty'); setResult(undefined); setNotice(''); setError('')
            }}>
              <option value="sample">15 досягнень, 13 підтверджених</option>
              <option value="empty">Порожнє зведення</option>
            </select>
          </label>
        </div>
        <div className="actions">
          <button className="control primary" disabled={busy || confirm || Boolean(block) || !runtimeReady || !found}
            onClick={() => void run()}>Перевірити запуск</button>
          <RouteLink className="text-link" to="/reports">До звичайних звітів</RouteLink>
        </div>
        <p role="status">{busy ? task === 'check' ? 'Перевіряємо встановлення…'
          : task === 'run' ? 'Звіряємо файли та запускаємо аналіз…'
            : progress?.verifying ? 'Перевіряємо цілісність моделі…' : 'Завантажуємо модель…' : notice}</p>
        {error && <p className="notice error" role="alert">{error}</p>}
        {result && <div className="analysis-result" role="status">
          <strong>Відповідь звірено зі штучним зведенням</strong>
          <p>Досягнень {result.records}, з них підтверджено {result.confirmed}. Різниця між показниками становить {result.difference}.</p>
          <p className="hint">Джерело — штучне зведення вище. Результат описує лише ці підсумки.</p>
        </div>}
      </li>
    </ol>
  </section>
}
