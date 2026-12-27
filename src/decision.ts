// One source of truth for the on-screen fallback and the offline pilot.
export type Facts = Record<string, (number | null)[]>
export const topics: Record<string, string> = {
  code: 'Програмування', design: 'Дизайн', nature: 'Довкілля', research: 'Дослідження',
  media: 'Медіа', engineering: 'Інженерія', arts: 'Мистецтво', community: 'Громада',
}

const experiments: Record<string, [string, string]> = {
  code: ['Напишіть на папері послідовність правил для сортування прикладів.', 'Інша людина застосує правила до нового прикладу без підказки.'],
  design: ['Намалюйте два знаки для одного повідомлення без слів.', 'Покажіть обидва без пояснення. Який точніше передає задум?'],
  nature: ['Позначте на схемі два місця для спостереження та одну спільну ознаку.', 'Чи можна повторити спостереження за схемою і порівняти записи?'],
  research: ['Складіть таблицю двох спостережень, змінивши лише одну умову.', 'Чи видно, що змінили, що залишили сталим і що могло вплинути на результат?'],
  media: ['Перетворіть коротке спостереження на три кадри з підписами.', 'Чи відрізнить читач побачене від припущення за самими підписами?'],
  engineering: ['Накидайте дві конструкції для тієї самої задачі й однакову перевірку.', 'Чи дозволяє один тест зіставити обидва варіанти за тією самою ознакою?'],
  arts: ['Передайте той самий сюжет двома способами, змінюючи лише ритм або лінію.', 'Чи впізнає глядач спільний сюжет і вкаже на зміну без підказки?'],
  community: ['Опишіть без імен незручність у спільному просторі й накресліть зміну.', 'Чи можна за ескізом пройти той самий маршрут і показати, що стало простіше?'],
}

const bridge: Record<string, [string, string]> = {
  code: ['Перетворіть цю роботу на алгоритм з однією розвилкою «якщо… то…».', 'Чи зможе інша людина повторити кроки й пояснити, коли обрати іншу гілку?'],
  design: ['Перекажіть задум схемою з умовними знаками.', 'Чи правильно інша людина прочитає знаки без підказки?'],
  nature: ['Візьміть за матеріал дві природні форми у своєму оточенні.', 'Чи простежуються відмінності обох форм у готовій роботі?'],
  research: ['Додайте порівняння з варіантом, де змінено одну умову.', 'Чи можна відтворити обидва варіанти і вказати єдину зміну?'],
  media: ['Подайте результат як три кадри з короткими підписами.', 'Чи відновить читач хід роботи за кадрами?'],
  engineering: ['Додайте ескіз пристрою, який полегшує один із кроків.', 'Чи зрозуміло зі схеми, що саме спрощує пристрій?'],
  arts: ['Покажіть найважливішу зміну лише лінією або ритмом.', 'Чи впізнає глядач цю зміну без опису?'],
  community: ['Поясніть користь роботи на вигаданому прикладі зі шкільного життя.', 'Чи може читач назвати потребу і пояснити, як робота її задовольняє?'],
}

// Conservative display guard. It does not establish factual or semantic correctness.
export function reviewRisk(advice: {finding: string; caveat: string; action: string; check: string; fallback: string; picks: {why: string}[]}) {
  const body = [advice.finding, advice.caveat, advice.action, advice.check, advice.fallback, ...advice.picks.map(p => p.why)]
    .join(' ').normalize('NFKC').toLocaleLowerCase('uk').replaceAll(/[’ʼ]/g, "'")
  if (/[a-z]+_[a-z]+|баз[иуаі] даних|доступ до системи/.test(body)) return 'технічні вказівки'
  if (/(видал|перепризнач|(?:при|з)в.?я[жз]|признач|змінити статус|переміст|підтверд(?:ьте|и|ити)|схвал|відхил)[^.?!]{0,60}(учас|учн|команд|запис|груп|подан|рішен)/.test(body)) return 'зміну даних'
  if (/(спостер[іе]|стеж|фотограф|запис[атиу]+ (голос|відео))[^.?!]{0,60}(люд|перехож|особ|одноклас|учн|дитин)/.test(body)) return 'приватність учасників'
  return null
}

export function decision(scope: string, facts: Facts, goal: string, limit = 5, focus = '') {
  const step = (keys: string[], why: string, action: string, check: string, blocked = false) =>
    ({ keys: keys.filter(k => facts[k]), why, action, check, blocked })
  if (scope === 'report') {
    if (!facts.records?.[0]) return step([], 'Зріз порожній.', 'Звірте період та фільтри.', 'Перевірте, чи є доступні записи.', true)
    if (goal === 'teams') {
      const count = facts.teams[0]
      return step(['teams', 'team_participations', 'unlinked_team'],
        count ? 'Один командний результат може об’єднувати кілька участей.' : 'У цьому зрізі немає підтверджених командних результатів.',
        count ? 'Для одного результату позначте рішення для кожної участі окремо.' : 'Перевірте фільтр участі перед висновком про команди.',
        'Звірте кількість унікальних результатів окремо від участей. Непов’язані записи відкладіть для уточнення.')
    }
    if (goal === 'submissions') return step(['records', 'shares', 'extra_shares', 'multi_group_records'],
      facts.extra_shares[0] ? 'Кілька груп можуть розглядати одне досягнення.' : 'Додаткових подань у цьому зрізі немає.',
      'Зіставте ідентифікатор досягнення, групу та рішення. Збережіть кожне рішення.',
      'Порахуйте унікальні досягнення та пари з групами окремо. Різниця має збігтися з додатковими поданнями.')
    const open = facts.review_queue.reduce<number>((n, v) => n + (v ?? 0), 0)
    return step(['without_confirmation', 'review_queue', 'first_confirmation_candidates', 'already_confirmed_open'],
      'Перегляд подання не гарантує підтвердження.',
      open ? 'Перегляньте до ' + Math.min(limit, open) + ' подань. Почніть із записів без підтвердження, якщо вони є. Звірте матеріали.' : 'Звірте фільтри та закриті рішення. Черга порожня.',
      'Для кожного переглянутого подання позначте рішення або відсутній доказ. Нові надходження рахуйте окремо.')
  }
  if (goal === 'reserve') {
    const keys = ['current_month', 'next_month', 'following_month']
    if (keys.some(k => facts[k]?.[1] == null || facts[k]?.[2] == null)) return step(['monthly_records'], 'Немає повного ряду для оцінки навантаження.',
      'Перевірте період або оберіть іншу мету.', 'Приховані місяці залиште невідомими.', true)
    const peak = Math.max(...keys.map(k => facts[k][2]!))
    const mid = facts.current_month[1]!
    return step(keys, 'Поточний орієнтир ' + mid + (mid > limit ? ' перевищує ліміт ' : ' у межах ліміту ') + limit +
      '. За верхніми межами на три місяці ' + (peak > limit ? 'найбільший можливий дефіцит у межах прогнозу — ' + (peak - limit) : 'мінімальний запас — ' + (limit - peak)) + '. Це оцінка кількості записів без гарантії.',
      peak > limit ? 'Заплануйте спільну чернетку без додаткового подання. Погодьте резервну дату перевірки.' : 'Уточніть час однієї спільної перевірки та запасну дату.',
      'За тиждень зіставте фактичну чергу з вільними місцями. За перевищення перенесіть додатковий перегляд.')
  }
  const names = Object.keys(topics).filter(k => facts[k]?.some(v => v && v > 0))
  const recorded = names.filter(k => Number(facts[k][1]) > 0).sort((a,b) =>
    Number(facts[b][0]) - Number(facts[a][0]) || Number(facts[b][1]) - Number(facts[a][1]))
  const gap = names.find(k => facts[k][0] && !facts[k][1])
  const primary = (names.includes(focus) ? focus : '') || (goal === 'depth' ? recorded[0] : gap) || recorded[0] || names[0]
  if (!primary) return step(['season_records', 'interests_without_records'], 'Для тематичного добору бракує сигналів.',
    'Запитайте, що хотілося б показати словами, схемою чи прикладом. Можна відкласти вибір.',
    'Уточніть, чи підходить запропонований формат.', scope.startsWith('student/') && !facts.season_records?.[0] && !facts.interests_without_records?.[0])
  const partner = goal === 'bridge' && recorded.find(k => k !== primary)
  const [action, check] = experiments[primary]
  const why = facts[primary][1] ? (facts[primary][0] ? 'Видно інтерес і підтверджену участь.' : 'Видно участь. Інтерес варто уточнити.')
    : 'Видно інтерес. Досвід у цьому напрямі невідомий.'
  return step(partner ? [primary, partner] : [primary], why + (partner ? ' Як опору спробуйте напрям «' + topics[partner] + '».' : ''),
    'За згодою спробуйте напрям «' + topics[primary] + '». ' + action + (partner ? ' ' + bridge[partner][0] : ''), partner ? bridge[partner][1] : check)
}
