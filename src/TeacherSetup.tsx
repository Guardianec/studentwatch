import { useEffect, useState } from 'react'
import { ArrowRight, ChartNoAxesColumnIncreasing, FolderOpen } from 'lucide-react'
import { apiAddress, configureConnection, type ApiFailure } from './api'
import { ErrorNotice, useAction } from './ui'

export function ServerSetup({ connected, skip, busy, error }: {
  connected: (version: string) => void; skip: () => void; busy: boolean; error?: ApiFailure
}) {
  const [address, setAddress] = useState('')
  const [reading, setReading] = useState(true)
  const action = useAction()
  useEffect(() => {
    let active = true
    void apiAddress().then((value) => { if (active) setAddress(value) }, () => {}).finally(() => {
      if (active) setReading(false)
    })
    return () => { active = false }
  }, [])
  return <main className="standard-page auth-page setup-page">
    <header className="page-heading"><p className="setup-step">Крок 1 з 3 · Підключення</p><h1>Підключіть Поступ</h1>
      <p>Перевірте запропоновану адресу або введіть адресу, яку надав ваш заклад.</p></header>
    <form className="form" onSubmit={(event) => {
      event.preventDefault()
      void action.run(async () => connected(await configureConnection(address)))
    }}>
      <label>Адреса сервера
        <input value={address} type="text" inputMode="url" autoComplete="url" spellCheck={false} required maxLength={255}
          onChange={(event) => { setAddress(event.target.value); action.clearError() }} disabled={reading || action.busy}
          aria-describedby="setup-address-help" aria-invalid={action.error?.code === 'address' || undefined} />
      </label>
      <p id="setup-address-help" className="hint">Вкажіть повну адресу сервера з https://. Для роботи на цьому ПК можна використати http://127.0.0.1 з номером порту.</p>
      <ErrorNotice error={action.error ?? error} />
      {action.busy && <p role="status">Перевіряємо зв’язок із сервером…</p>}
      <div className="actions">
        <button type="submit" className="control primary" disabled={reading || action.busy || busy}>Перевірити й продовжити <ArrowRight size={17} aria-hidden="true" /></button>
        <button type="button" className="text-link" disabled={action.busy || busy} onClick={skip}>Перейти до звичайного входу</button>
      </div>
    </form>
  </main>
}

export function FirstAction({ finish, busy, error }: { finish: (path: string) => void; busy: boolean; error?: ApiFailure }) {
  return <main className="standard-page auth-page setup-page">
    <header className="page-heading"><p className="setup-step">Крок 3 з 3 · Робочий простір</p><h1>З чого почати?</h1>
      <p>Підключення й вхід готові. Виберіть, куди перейти в кабінеті вчителя.</p></header>
    <ul className="setup-actions">
      <li><button disabled={busy} onClick={() => finish('/groups')}><FolderOpen size={21} aria-hidden="true" /><span><strong>Відкрити групи</strong>
        <small>Переглянути учасників або створити навчальну групу.</small></span><ArrowRight size={17} aria-hidden="true" /></button></li>
      <li><button disabled={busy} onClick={() => finish('/reports')}><ChartNoAxesColumnIncreasing size={21} aria-hidden="true" /><span><strong>Сформувати звіт</strong>
        <small>Обрати рік і групу, переглянути досягнення або вивантажити CSV.</small></span><ArrowRight size={17} aria-hidden="true" /></button></li>
    </ul>
    <ErrorNotice error={error} />
    <button className="text-link" disabled={busy} onClick={() => finish('/overview')}>До огляду</button>
  </main>
}
