import { useEffect, useRef, useState } from 'react'
import { CircleHelp } from 'lucide-react'
import { apiAddress, type User } from './api'
import { useNavigation } from './navigation'

const pupil = [
  ['/groups','Приєднайтеся до групи','У розділі «Групи» введіть отриманий від учителя код. Зачекайте на схвалення заявки.'],
  ['/portfolio','Додайте досягнення','У портфоліо виберіть конкурс, вкажіть результат і групи, які його побачать. Диплом можна додати пізніше. Чернетку вчитель не перевіряє.'],
  ['/notifications','Перевірте відповідь','Тут з’являються повідомлення про рішення. Якщо просять уточнити дані, відкрийте запис, виправте й подайте його повторно.'],
  ['/profile','Уточніть свій профіль','Перевірте клас і вкажіть, що вас цікавить. Інтереси допомагають обрати заняття. Вони не додають балів до рейтингу.'],
]
const teacher = [
  ['/settings','Перевірте підключення','Переконайтеся, що працюєте на сервері свого закладу. Для звичайної перевірки досягнень локальна модель не потрібна.'],
  ['/groups','Запросіть учнів','Створіть групу або відкрийте наявну. Поділіться запрошенням лише з потрібними учнями. Перевірте заявки.'],
  ['/inbox','Розгляньте подання','У «Вхідних» відкрийте запис, перевірте результат і наявні докази. Якщо відомостей бракує, попросіть уточнення. Рішення діє у вашій групі.'],
  ['/reports','Сформуйте звіт','Оберіть навчальний рік та групу. Звірте кількість досягнень і подань перед друком або збереженням CSV.'],
  ['/students','Сплануйте наступний крок','Відкрийте учня й порівняйте інтереси з підтвердженими записами. Якщо доступний локальний аналіз, спершу прочитайте план без ШІ. Приклад моделі — пропозиція. Звірте джерела.'],
]

// The guide never clicks controls. Navigation uses the same unsaved-form guard as the menu.
export default function Guide({user}:{user:User}) {
  const {path,navigate}=useNavigation()
  const steps=user.role==='teacher'?teacher:pupil
  const dismissed=useRef(false)
  const [key,setKey]=useState('')
  const [step,setStep]=useState(-2)
  const [paused,setPaused]=useState(0)
  const [volatile,setVolatile]=useState(false)
  const title=useRef<HTMLHeadingElement>(null)
  const help=useRef<HTMLButtonElement>(null)
  useEffect(()=>{
    let live=true
    apiAddress().then(origin=>{
      if(!live)return
      const storage=['postup.guide.v1',origin,user.role,user.id].join('|')
      setKey(storage)
      try{
        const saved=localStorage.getItem(storage)
        if(saved==='done'){dismissed.current=true;return}
        const n=Number(saved)
        if(Number.isInteger(n)&&n>0&&n<steps.length)setPaused(n)
        setStep(-1)
      }catch{setVolatile(true);setStep(-1)}
    }).catch(()=>{if(live){setVolatile(true);setStep(-1)}})
    return ()=>{live=false}
  },[user.id,user.role,steps])
  function save(value:string){
    try{if(key)localStorage.setItem(key,value)}catch{setVolatile(true)}
  }
  function jump(i:number){
    setStep(i)
    setPaused(i)
    if(!dismissed.current)save(String(i))
    navigate(steps[i][0])
  }
  function close(done:boolean){
    setStep(-2)
    if(done){dismissed.current=true;save('done');setPaused(0)}
    requestAnimationFrame(()=>help.current?.focus())
  }
  useEffect(()=>{
    if(step<0)return
    const frame=requestAnimationFrame(()=>title.current?.focus())
    function escape(e:KeyboardEvent){
      if(e.key==='Escape' && !e.defaultPrevented && !document.querySelector('dialog[open]'))close(false)
    }
    window.addEventListener('keydown',escape)
    return ()=>{cancelAnimationFrame(frame);window.removeEventListener('keydown',escape)}
  },[step,path])
  const current=steps[step]
  return <aside className={'guide '+(step===-2?'guide-closed':'')} aria-label="Довідка">
    {step===-2 ? <button className="guide-help" ref={help} onClick={()=>jump(paused)}><CircleHelp size={16} aria-hidden/> Довідка</button> :
    step===-1 ? <>
      <strong>{paused?'Залишилися кроки знайомства':'Вперше в кабінеті?'}</strong>
      <button className="text-link" onClick={()=>jump(paused)}>{paused?'Продовжити огляд':'Показати основні дії'}</button>
      <button className="text-link" onClick={()=>close(true)}>Не показувати знову</button>
    </> : <>
      <div><small>Знайомство · {step+1} з {steps.length}</small>
        <h2 tabIndex={-1} ref={title}>{current[1]}</h2>
        <p>{current[2]}</p>
        {path!==current[0] && <button className="text-link" onClick={()=>navigate(current[0])}>Перейти до розділу</button>}
      </div>
      <div className="guide-buttons">
        {step>0 && <button className="control" onClick={()=>jump(step-1)}>Попередній крок</button>}
        {step+1<steps.length?<button className="control primary" onClick={()=>jump(step+1)}>Наступний крок</button>:
          <button className="control primary" onClick={()=>close(true)}>Завершити огляд</button>}
        <button className="text-link" onClick={()=>close(false)}>Закрити</button>
        <button className="text-link" onClick={()=>close(true)}>Не показувати знову</button>
      </div>
    </>}
    {volatile&&step!==-2&&<small>Зберегти вибір на цьому пристрої не вдалося.</small>}
  </aside>
}
