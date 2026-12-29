import { useEffect, useRef, useState } from 'react'
import { ShieldCheck, X } from 'lucide-react'
import { api } from './api'
import { ErrorNotice, useAction } from './ui'

type State = {
  enabled: boolean
  remaining: number
  privileged: boolean
  sessions: { id: string; start: string; client: string; current: boolean }[]
}

export function Security({ guest = false }: { guest?: boolean }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [state, setState] = useState<State>()
  const [open, setOpen] = useState(false)
  const [secret, setSecret] = useState('')
  const [codes, setCodes] = useState<string[]>([])
  const [notice, setNotice] = useState('')
  const action = useAction()
  function show() {
    setOpen(true)
    if (!guest) void action.run(async () => setState(await api<State>('/api/security/')))
  }
  useEffect(() => {
    if (guest && location.hash === '#security') setOpen(true)
  }, [guest])
  useEffect(() => {
    if (open) dialog.current?.showModal()
  }, [open])
  function revoke(revoke: string) {
    void action.run(async () => {
      setState(await api<State>('/api/security/', 'POST', { revoke }))
      setNotice('Список сеансів оновлено.')
    })
  }
  const active = state?.enabled
  const canEnroll = guest || state
  return <>
    <button type="button" className={guest ? 'text-link' : 'control security-trigger'} onClick={show} aria-label={guest ? undefined : 'Безпека облікового запису'}>
      {guest ? 'Підключити другий фактор за запрошенням' : <><ShieldCheck size={17} aria-hidden /><span>Безпека</span></>}
    </button>
    {open && <dialog className="account-security" ref={dialog} aria-labelledby="security-title" onClose={() => {
      setOpen(false)
      setState(undefined)
      setSecret('')
      setCodes([])
      setNotice('')
      action.clearError()
      if (guest && location.hash === '#security') history.replaceState(null, '', location.pathname)
    }} onCancel={event => { if (action.busy) event.preventDefault() }}>
      <div className="security-head">
        <h2 id="security-title">Безпека облікового запису</h2>
        <button className="icon-button" disabled={action.busy} onClick={() => dialog.current?.close()} aria-label="Закрити"><X size={20} /></button>
      </div>
      {codes.length ? <section aria-live="polite">
        <h3>Збережіть резервні коди</h3>
        <p>Другий фактор підключено. Інші сеанси завершено. Якщо телефон недоступний, введіть один із кодів разом із паролем. Кожен код діє один раз.</p>
        <p>Збережіть їх у менеджері паролів або на папері окремо від телефону. Після закриття коди більше не з’являться.</p>
        <pre>{codes.join('\n')}</pre>
        <button className="control primary" onClick={() => dialog.current?.close()}>Я зберіг коди</button>
      </section> : <>
        {state && !secret && <section>
          <h3>Активні сеанси</h3>
          {state.sessions.map(item => <div className="security-row" key={item.id}>
            <span>{item.client === 'admin' ? 'Адмінпанель' : item.client === 'teacher' ? 'Кабінет учителя' : 'Кабінет учня'} · {new Date(item.start).toLocaleString('uk-UA')}</span>
            {item.current ? <strong>Цей сеанс</strong> : <button className="control" disabled={action.busy} onClick={() => revoke(item.id)}>Завершити</button>}
          </div>)}
          {state.sessions.length > 1 && <button className="control" disabled={action.busy} onClick={() => revoke('others')}>Завершити всі інші сеанси</button>}
          <p role="status">{notice}</p>
        </section>}
        {canEnroll && <form className="form" onSubmit={event => {
          event.preventDefault()
          const form = event.currentTarget
          const data = Object.fromEntries(new FormData(form))
          void action.run(async () => {
            const reply = await api<{ secret?: string; codes?: string[] }>('/api/security/enroll/', 'POST', data)
            form.reset()
            setSecret(reply.secret || '')
            setCodes(reply.codes || [])
          })
        }}>
          <h3>{active ? 'Замінити застосунок для кодів' : 'Двофакторний вхід'}</h3>
          {secret ? <>
            <p>У застосунку для кодів додайте «Поступ» із ключем нижче. Оберіть коди за часом, 6 цифр, 30 секунд. Нікому не передавайте ключ.</p>
            <code>{secret}</code>
            <label>Код із застосунку<input name="confirm" required inputMode="numeric" pattern="[0-9]{6}" autoComplete="one-time-code" /></label>
            <p className="hint">Маєте 5 хвилин. Після підтвердження збережіть резервні коди.</p>
          </> : <>
            <p>{active ? `Резервних кодів залишилося — ${state.remaining}. Після заміни попередні коди втратять чинність.` : 'Для входу знадобиться пароль і код із застосунку на телефоні.'}</p>
            {guest && <label>Логін<input name="username" autoComplete="username" required /></label>}
            <label>Поточний пароль<input type="password" name="password" autoComplete="current-password" required maxLength={128} /></label>
            {active ? <label>Чинний код або резервний код<input type="password" name="otp" autoComplete="one-time-code" required /></label>
              : (guest || state?.privileged) && <label>Запрошення від адміністратора<input type="password" name="invite" autoComplete="off" required maxLength={512} /></label>}
          </>}
          <button className="control primary" disabled={action.busy}>{action.busy ? 'Перевіряємо…' : secret ? 'Підтвердити код' : 'Отримати ключ налаштування'}</button>
        </form>}
        <ErrorNotice error={action.error} />
      </>}
    </dialog>}
  </>
}
