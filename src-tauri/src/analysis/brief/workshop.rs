//! Local creative work is confined to a fictional, editable example. Facts,
//! eligibility, priorities, checks and their links are never supplied by the LLM.
use super::*;

#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Material {
    #[serde(rename(deserialize = "context"))]
    scene: String,
    #[serde(rename(deserialize = "left"))]
    a: String,
    #[serde(rename(deserialize = "right"))]
    b: String,
}

#[derive(Clone, Serialize, Deserialize)]
pub(super) struct Lab {
    keys: Vec<String>,
    material: Material,
    labels: [String; 2],
    product: String,
    priority: String,
    method: String,
}

fn signal(s: &Source, key: &str, index: usize) -> Option<u32> {
    s.facts.get(key)?.get(index).copied().flatten()
}
fn amount(s: &Source, key: &str) -> u32 {
    signal(s, key, 0).unwrap_or_default()
}

struct Plan {
    keys: Vec<String>,
    labels: [&'static str; 2],
    priority: String,
    product: String,
    action: String,
    test: String,
    question: &'static str,
    simpler: &'static str,
    request: String,
    picks: Vec<Pick>,
}
fn audit(task: &Task, s: &Source) -> Result<Plan, &'static str> {
    let limit = task.capacity.filter(|n| *n > 0).ok_or("request")?;
    let keys = |names: &[&str]| names.iter().map(|k| k.to_string()).collect();
    let mut p = Plan {
        keys: vec![],
        labels: ["А", "Б"],
        priority: String::new(),
        product: String::new(),
        action: String::new(),
        test: String::new(),
        question: "Чи однакові фільтри звіту й матеріалів, із якими ви звіряєте результат?",
        simpler: "Почніть з одного рядка. Якщо бракує доказу, залиште питання відкритим.",
        request: String::new(),
        picks: vec![],
    };
    match task.goal.as_str() {
        "confirmation" => {
            let queue = s
                .facts
                .get("review_queue")
                .ok_or("invalid")?
                .iter()
                .flatten()
                .sum::<u32>();
            let first = amount(s, "first_confirmation_candidates");
            let cross = amount(s, "already_confirmed_open");
            p.keys = keys(&[
                "review_queue",
                "first_confirmation_candidates",
                "already_confirmed_open",
            ]);
            p.priority=format!("Відкритих подань — {queue}. Унікальних записів у черзі без підтвердження — {first}. Подань із підтвердженням деінде — {cross}.");
            p.product = "Чернетка запиту на уточнення".into();
            p.labels = ["У матеріалі зазначено", "Додатковий доказ"];
            p.request="context — назва конкурсу винаходів. left — напис на сертифікаті про участь без місця. right — точний рядок з протоколу про призове місце в тому ж конкурсі. Тільки тексти документів без дат.".into();
            let batch = queue.min(limit);
            p.action = if queue == 0 {
                "Черга порожня. Перевірте фільтр і підготуйте тест для наступного надходження."
                    .into()
            } else {
                format!("Кількість подань для перегляду цього тижня — до {batch}. {} Для кожного запишіть заявлений результат, дослівну опору в матеріалі й одне питання про розбіжність.",if first>0{"Спершу розгляньте записи без підтвердження."}else{"Звірте рішення саме своєї групи."})
            };
            p.test="Закрийте Б. Яку частину результату можна обґрунтувати лише з А? Відкрийте Б і позначте, яке саме слово змінило висновок. Якщо відмінності немає, вкажіть, чого досі бракує. Вдалий запит називає саме відсутню ознаку. Якщо джерела не можна пов’язати, залиште її непідтвердженою.".into();
        }
        "submissions" => {
            let extra = amount(s, "extra_shares");
            let multi = amount(s, "multi_group_records");
            p.keys = keys(&["records", "shares", "extra_shares", "multi_group_records"]);
            p.priority = format!(
                "Досягнень у кількох групах — {multi}. Додаткових подань — {extra}. {}",
                if extra > 0 {
                    "Звіряйте один запис із кожною його групою."
                } else {
                    "У цьому зрізі додаткових подань немає. Звірте межі фільтра."
                }
            );
            p.product = "Карта «досягнення → група → рішення»".into();
            p.labels = ["Підпис із першого списку", "Підпис із другого списку"];
            p.request="Вигадай шкільну виставку. context — її тема. left — заголовок оголошення про цю виставку в першому класі. right — заголовок іншого оголошення про ту ж виставку в іншому класі. Обидва заголовки мають згадувати тему.".into();
            p.action=format!("На прикладі покладіть А і Б спершу під один ідентифікатор, потім під різні. Запишіть обидва підсумки. У звіті цього тижня звірте подання за ідентифікатором і групою, зберігаючи кожне рішення. Кількість для перевірки — до {}.",limit.min(amount(s,"shares")));
            p.test="В обох пробах є два подання. За одного ідентифікатора має бути одне досягнення, за різних — два. Підписи самі цього не доводять. Якщо групи не видно, позначте прогалину замість об’єднання записів.".into();
        }
        "teams" => {
            let (teams, parts) = (amount(s, "teams"), amount(s, "team_participations"));
            p.keys = keys(&["teams", "team_participations", "unlinked_team"]);
            p.priority = if teams > 0 {
                format!("Командних результатів — {teams}, підтверджених участей — {parts}. Перевірте їх окремо.")
            } else {
                "У зрізі немає підтверджених командних результатів. Перевірте фільтр участі. Не узагальнюйте на інші групи.".into()
            };
            p.product = "Два окремі підрахунки".into();
            p.labels = ["Внесок першої ролі", "Внесок другої ролі"];
            p.request="Двоє дітей створили разом одну настільну гру. context — тема гри. left — одне речення про те, що саме намалював перший гравець для цієї гри. right — одне речення про те, яке правило цієї гри придумав другий гравець.".into();
            p.action="На прикладі дайте обом внескам один код результату та різні умовні позначки учасників. Зробіть дві колонки — унікальні результати й пари «учасник — команда». Потім звірте відповідні підсумки доступного звіту.".into();
            p.test="Закрийте внесок Б, потім відкрийте. У прикладі кількість участей має зрости з однієї до двох, спільний результат лишитися одним. Якщо у звіті зв’язку не видно, позначте його невідомим.".into();
        }
        _ => return Err("request"),
    }
    Ok(p)
}

fn exercise(key: &str) -> (&'static str, &'static str, &'static str) {
    match key{
        "code"=>("умовне правило на папері","запишіть одну розвилку «якщо … то … інакше …» та проведіть обидва входи через неї","два вхідні повідомлення для робота, який сортує іграшки за кольором. В обох вкажи одну й ту саму іграшку. Зміни лише колір. Не називай результат сортування"),
        "design"=>("дві піктограми","позначте кожну ситуацію окремим знаком без слів, змінюючи лише одну деталь","два короткі описи дверей до однієї кімнати. У left опиши тільки відчинені двері. У right опиши тільки зачинені двері. Не згадуй обидва стани в одному описі"),
        "nature"=>("картка спостереження","позначте спільну ознаку природного об’єкта й покажіть на схемі, як вона відрізняється","місце для спостереження за однією рослиною на шкільному подвір’ї"),
        "research"=>("план чесного порівняння","у двох рядках виділіть змінену умову, спільну умову та спосіб вимірювання","два ескізи паперового літачка з різною шириною крила. Вкажи ширину в сантиметрах, без висновку про політ"),
        "media"=>("пара заголовків","напишіть окремий заголовок для кожного повідомлення без доданих пояснень причин","два короткі повідомлення про виставку шкільних малюнків. Повтори речення про виставку, змінивши лише місце проведення"),
        "engineering"=>("ескіз з випробуванням","накресліть дві версії конструкції та позначте місце, яке змінює її роботу","призначення паперового мосту в уявному місті іграшок"),
        "arts"=>("два кадри без слів","передайте обидві сцени тільки лінією або штрихом, не змінюючи головний предмет","два описи руху того самого м’яча. Змінюється лише напрям руху"),
        _=>("схема спільного простору","намітьте два способи організувати той самий простір і вкажіть, яку потребу враховує кожен","уявна стежка в шкільному саду. Придумай два різних місця, де кущ звужує прохід. Почни кожне повідомлення словами «Кущ росте» та вкажи місце відносно орієнтира на стежці, наприклад біля містка. Змінюй тільки місце куща"),
    }
}

fn assessment(key: &str) -> &'static str {
    match key{
        "code"=>"Застосуйте правило до А і Б. Вони мають потрапити в різні гілки. Замініть вирішальну ознаку в А і перевірте, чи змінився вихід.",
        "research"|"nature"=>"Зіставте рядки й обведіть єдину відмінність. Чи збігається решта умов? Назвіть ще одну можливу причину різниці і спосіб її виключити.",
        "engineering"=>"Закрийте описи. За ескізами вкажіть єдину змінену деталь. Назвіть спільне випробування й ознаку, за якою зможете порівняти версії.",
        "community"=>"Пройдіть обидва маршрути подумки. На кожній схемі вкажіть конкретне місце, яке вирішує саме відповідну проблему. Поміняйте умови місцями. Що перестало працювати?",
        "media"=>"Покажіть заголовки й повідомлення впереміш. Читач має відновити обидві пари й підкреслити в повідомленні опору для кожної деталі заголовка.",
        _=>"Приберіть позначки А і Б. Дайте іншій людині дві умови й дві частини роботи впереміш. Критерій — обидві пари відновлено без підказки й названо вирішальну ознаку.",
    }
}

fn learning(task: &Task, s: &Source) -> Result<Plan, &'static str> {
    let group = task.scope.starts_with("group/");
    let mut topics: Vec<_> = TOPICS
        .iter()
        .copied()
        .filter(|k| amount(s, k) > 0 || signal(s, k, 1).unwrap_or(0) > 0)
        .collect();
    let bridge = task.goal == "bridge";
    let depth = task.goal == "depth";
    let simple = task.goal == "access";
    topics.sort_by_key(|k| {
        let stated = amount(s, k) > 0;
        let known = signal(s, k, 1).unwrap_or(0);
        std::cmp::Reverse((
            *k == task.query,
            if depth { known > 0 } else { stated },
            if depth { stated } else { known == 0 },
            known,
        ))
    });
    let first = *topics.first().ok_or("empty")?;
    let partner = if bridge || group {
        topics
            .iter()
            .copied()
            .skip(1)
            .find(|k| signal(s, k, 1).unwrap_or(0) > 0)
            .or_else(|| topics.get(1).copied())
    } else {
        None
    };
    let (name, make, contrast) = exercise(first);
    let mut keys = vec![first.to_string()];
    let mut priority = if group {
        "Спільна проба за відкритими напрямами групи.".to_owned()
    } else if amount(s, first) > 0 && signal(s, first, 1).is_none() {
        "Інтерес є. Дані про підтвердження невідомі. Уточніть попередній досвід.".into()
    } else if amount(s, first) > 0 && signal(s, first, 1) == Some(0) {
        "Інтерес є, підтверджень у зрізі немає. Запитайте, чи хочеться спробувати.".into()
    } else if amount(s, first) > 0 {
        "Напрям є в інтересах і підтверджених записах. Запропонуйте нову пробу за згодою.".into()
    } else {
        "Є підтверджена участь. Уточніть, чи цей напрям досі цікавий.".into()
    };
    let companion = partner
        .map(|key| {
            keys.push(key.into());
            let link = match key {
                "arts" => "Передайте відмінність ще й двома штрихами різного характеру.",
                "code" => "Подайте відмінність як правило з двома виходами «якщо … інакше …».",
                "media" => "Оформіть результат як два короткі підписи для шкільної газети.",
                "design" => "Додайте знак для кожного варіанта й поясніть позначення в легенді.",
                "research" => "Зафіксуйте в таблиці змінену умову й те, що має лишитися сталим.",
                "engineering" => "Накресліть пристрій для порівняння і покажіть точку перевірки.",
                "nature" if first=="community" => "Позначте, де росте кущ. Проведіть доступний обхід, зберігаючи рослину. Чи залишиться вільний прохід, коли кущ розростеться?",
                "nature" => "Перенесіть відмінність на приклад із двома станами рослини.",
                _ => "Додайте до кожного варіанта підпис про користь для спільного простору.",
            };
            format!(" Як поєднати з напрямом «{}»? {link}", topic_name(key))
        })
        .unwrap_or_default();
    let mut mode = if simple {
        "Почніть усно з А. Перейдіть до Б, якщо учневі цікаво."
    } else {
        "Спробуйте цього тижня на папері."
    };
    if group {
        mode = "Зробіть один спільний аркуш. Одна підгрупа готує А, інша — Б.";
        if let Some(limit) = task.capacity {
            let months = ["current_month", "next_month", "following_month"];
            if let Some(high) = months
                .iter()
                .map(|k| signal(s, k, 2))
                .collect::<Option<Vec<_>>>()
                .and_then(|v| v.into_iter().max())
            {
                keys.extend(months.map(str::to_owned));
                if high > limit {
                    priority=format!("За найбільшою верхньою межею ({high}) при ліміті {limit} дефіцит записів — {}. Це сценарій, без гарантії.",high-limit);
                    mode="Без нових подань. Дві підгрупи звіряють половини одного аркуша між собою. Учитель розгляне лише суперечність у наступне вільне вікно.";
                } else {
                    priority=format!("Ліміт {limit}, найбільша верхня межа {high}. Найменший запас за кількістю записів — {}. Звірте фактичну чергу.",limit-high);
                    mode = if high == limit {
                        "Запасу немає. Зробіть один спільний аркуш для взаємоперевірки без нового подання."
                    } else {
                        "Заплануйте одну спільну перевірку аркуша вчителем, лише якщо запас збережеться. Підгрупи обміняються частинами А і Б."
                    };
                }
            }
        }
    }
    let mut ranked: Vec<_> = s
        .choices
        .iter()
        .enumerate()
        .filter(|(_, c)| c.topics.iter().any(|k| k == first) && (!simple || c.beginner))
        .collect();
    ranked.sort_by_key(|(_, c)| {
        (
            !partner.is_some_and(|k| c.topics.iter().any(|t| t == k)),
            !c.beginner,
            c.days,
            c.id,
        )
    });
    let picks: Vec<Pick> = ranked
        .into_iter()
        .take(2)
        .map(|(i, c)| {
            let format = match c.format.as_str() {
                "fieldwork" => "польова проба",
                "project" => "проєкт",
                "workshop" => "майстерня",
                "open_session" => "відкрита зустріч",
                "sprint" => "спринт",
                "club" => "гурток",
                "exhibition" => "виставка",
                _ => "формат за карткою",
            };
            Pick {
                slot: SLOTS[i].into(),
                why: format!(
                    "Збіг за напрямом «{}» · {format}{}. Звірте умови перед вибором.",
                    topic_name(first),
                    if c.beginner {
                        " · для початківців"
                    } else {
                        ""
                    }
                ),
            }
        })
        .collect();
    let connection = partner
        .map(|key| format!(" Стиль для теми «{}».", topic_name(key)))
        .unwrap_or_default();
    let emphasis = if group {
        "Робота для спільної виставки."
    } else if simple {
        "Проба для початківців."
    } else if depth {
        "Порівняння для майстерні."
    } else {
        "Міжпредметна проба."
    };
    let goal = if depth {
        "Додайте ускладнення — придумайте третій випадок, який перевірить межу вашого рішення."
    } else {
        ""
    };
    Ok(Plan{priority,keys,labels:["Умова А","Умова Б"],product:format!("{} · {name}",topic_name(first)),
        action:format!("{mode} Спершу перевірте, що саме відрізняється. Якщо відмінностей кілька, залиште одну. Далі {make}.{companion} {goal}").trim().to_string(),
        test:format!("{} Якщо не вийде, змініть одну деталь та повторіть.{}",assessment(first),if group{" Перед наступною перевіркою повторно звірте вільні місця."}else{""}),
        question:"Яку деталь довелося б уточнити, щоб не сплутати варіанти?",
        simpler:"Якщо паперу або партнера немає, опишіть А усно. Змініть одну ознаку для Б і назвіть, що довелося б переробити.",
        request:format!("Тема «{}». {emphasis}{connection} У полі context вкажи спільний сюжет двома словами. У полях left та right створи {contrast}. По одному короткому опису на поле.",topic_name(first)),picks})
}

fn plan(s: &Source, t: &Task) -> Result<Plan, &'static str> {
    s.validate()?;
    s.allow_plan(t)?;
    if t.goal == "reserve"
        && ["current_month", "next_month", "following_month"]
            .iter()
            .any(|k| signal(s, k, 2).is_none() || signal(s, k, 1).is_none())
    {
        return Err("empty");
    }
    if t.scope == "report" {
        audit(t, s)
    } else {
        learning(t, s)
    }
}
// Two independently generated paragraphs can silently change every variable.
// Let the model invent the setting, select a measurement and supply both readings.
// The unit and measured object must be identical across the two observations.
fn axes(p: &Plan) -> Option<&'static [&'static str]> {
    match p.keys.first()?.as_str() {
        "engineering" => Some(&[
            "Довжина прольоту в сантиметрах",
            "Кількість шарів паперу",
            "Ширина опори в сантиметрах",
        ]),
        "nature" => Some(&[
            "Кількість відкритих квіток",
            "Кількість нових листків",
            "Висота паростка в сантиметрах",
        ]),
        _ => None,
    }
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Comparison {
    context: String,
    measure: String,
    left: u8,
    right: u8,
}
fn decode(p: &Plan, raw: &str) -> Option<Material> {
    let Some(allowed) = axes(p) else {
        let m: Material = serde_json::from_str(raw).ok()?;
        let a = m.a.to_lowercase();
        let b = m.b.to_lowercase();
        match p.keys.first()?.as_str() {
            "design"
                if ![&a, &b].iter().all(|x| x.contains("двер"))
                    || !a.contains("відчин")
                    || a.contains("зачин")
                    || !b.contains("зачин")
                    || b.contains("відчин") =>
            {
                return None
            }
            "community"
                if [&a, &b]
                    .iter()
                    .any(|x| !x.contains("кущ") || x.split_whitespace().count() < 4) =>
            {
                return None
            }
            _ => return Some(m),
        }
    };
    let c: Comparison = serde_json::from_str(raw).ok()?;
    if !allowed.contains(&c.measure.as_str())
        || c.left == c.right
        || ![c.left, c.right].iter().all(|n| (1..=30).contains(n))
    {
        return None;
    }
    let line = |value| format!("{} — {value}", c.measure);
    Some(Material {
        scene: c.context,
        a: line(c.left),
        b: line(c.right),
    })
}

impl Material {
    fn acceptable(&self) -> bool {
        let normalize = |s: &str| {
            s.chars()
                .filter(|c| c.is_alphanumeric())
                .collect::<String>()
                .to_lowercase()
        };
        let a = normalize(&self.a);
        let b = normalize(&self.b);
        if a == b || a == normalize(&self.scene) || b == normalize(&self.scene) {
            return false;
        }
        [&self.a, &self.b, &self.scene].iter().all(|v| {
            let lower = v.to_lowercase();
            v.chars().count() <= 180
                && v.chars().filter(|c| ('а'..='я').contains(c)).count() >= 5
                && !v
                    .chars()
                    .any(|c| c.is_control() || c.is_ascii_alphabetic() || "@<>_%".contains(c))
                && ![
                    "пожаловать",
                    "ы",
                    "э",
                    "ё",
                    "ъ",
                    "ім’я",
                    "прізвищ",
                    "учень має",
                    "учениця має",
                    "записів уч",
                    "в базі",
                    "видал",
                    "підтвердьте",
                    "посилання",
                    "пароль",
                    "вогн",
                    "пожеж",
                    "війна",
                    "травм",
                    "згор",
                    "горіння",
                    "свічк",
                    "полум",
                    "сірник",
                    "вибух",
                    "запали",
                    "підпал",
                    "кислот",
                    "отрут",
                    "порох",
                    "збро",
                    "гострий ніж",
                    "системн",
                    "учасник має",
                    "персональн",
                    "телефон",
                    "школяр має",
                    "досвід уч",
                ]
                .iter()
                .any(|w| lower.contains(w))
        }) && self.a.split_whitespace().count() >= 2
            && self.b.split_whitespace().count() >= 2
    }
}
impl Lab {
    pub(super) fn validate(&self, a: &Advice, s: &Source) -> Result<Vec<u64>, &'static str> {
        if !self.material.acceptable()
            || self.keys.is_empty()
            || !self.keys.contains(&a.evidence)
            || self.keys.iter().any(|k| {
                !s.facts
                    .get(k)
                    .is_some_and(|v| v.iter().any(Option::is_some))
            })
            || a.picks.len() > 2
        {
            return Err("invalid");
        }
        let mut ids = Vec::new();
        for p in &a.picks {
            let index = SLOTS
                .iter()
                .position(|&slot| slot == p.slot)
                .ok_or("invalid")?;
            let c = s.choices.get(index).ok_or("invalid")?;
            if ids.contains(&c.id) || !c.topics.iter().any(|k| self.keys.contains(k)) {
                return Err("invalid");
            }
            ids.push(c.id)
        }
        Ok(ids)
    }
}

pub(super) fn payload(
    model: &Model,
    t: &Task,
    s: &Source,
    attempt: usize,
) -> Result<Value, &'static str> {
    let p = plan(s, t)?;
    let correction = if attempt == 0 {
        ""
    } else {
        "Перепиши простіше. Лише українська кирилиця. Зроби суттєву відмінність між двома прикладами."
    };
    let (prompt, format) = if let Some(measures) = axes(&p) {
        let (_, _, scenario) = exercise(&p.keys[0]);
        let description = if p.keys[0] == "engineering" {
            "Два ескізи одного паперового мосту."
        } else {
            "Два уявні спостереження за тією самою квітковою рослиною."
        };
        let prompt=format!("{description} Вигадай {scenario}. У полі context назви конкретний об’єкт спостереження та місце у трьох або чотирьох словах українською, без метафор, чисел і власних назв. Обери цікавий показник для порівняння у measure. Задай дві різні величини від 1 до 30 у left і right. {correction}");
        let numbers = json!({"type":"integer","minimum":1,"maximum":30});
        (
            prompt,
            json!({"type":"object","properties":{"context":{"type":"string"},"measure":{"type":"string","enum":measures},"left":numbers,"right":numbers},
             "additionalProperties":false,"required":["context","measure","left","right"]}),
        )
    } else {
        let prompt=format!("Вигадай навчальний приклад українською. {} Без імен та інструкцій. Пиши коротко й природно. Уникай метафор, узгоджуй відмінки. Порівняй один предмет за однією ознакою. {correction}",p.request);
        (
            prompt,
            json!({"type":"object","properties":{"context":{"type":"string"},"left":{"type":"string"},"right":{"type":"string"}},
            "additionalProperties":false,"required":["context","left","right"]}),
        )
    };
    Ok(
        json!({"model":model.name,"prompt":prompt,"stream":false,"think":false,"keep_alive":"2m","format":format,
        "options":{"seed":if attempt==0{19}else{71},"temperature":0.2,"num_ctx":brief_context(model),"num_predict":340}}),
    )
}

pub(super) async fn create(
    runtime: &mut Runtime,
    timings: &mut Vec<Value>,
    model: &Model,
    t: &Task,
    s: &Source,
) -> Result<Advice, &'static str> {
    let p = plan(s, t)?;
    for attempt in 0..2 {
        let request = payload(model, t, s, attempt)?;
        let response = runtime
            .request(
                "/api/generate",
                request,
                Duration::from_secs(model.inference_seconds),
            )
            .send()
            .await
            .map_err(http_error)?;
        if !response.status().is_success() {
            return Err("inference");
        }
        let body = read_json(response, 131072).await?;
        if body["model"] != model.name || body["done"] != true {
            return Err("invalid");
        }
        let mut pass = json!({"load_ns":body["load_duration"],"prompt_ns":body["prompt_eval_duration"],"eval_ns":body["eval_duration"],
            "prompt_tokens":body["prompt_eval_count"],"tokens":body["eval_count"],"total_ns":body["total_duration"],"reason":body["done_reason"],"accepted":false});
        if cfg!(test) {
            pass["raw"] = body["response"].clone();
        }
        timings.push(pass);
        let Some(material) = decode(&p, body["response"].as_str().unwrap_or("")) else {
            continue;
        };
        if body["done_reason"] != "stop" || !material.acceptable() {
            continue;
        }
        let evidence = if t.goal == "reserve" {
            "current_month".into()
        } else {
            p.keys[0].clone()
        };
        let advice = Advice {
            evidence,
            finding: material.scene.clone(),
            action: p.action,
            check: p.test,
            caveat: p.question.into(),
            fallback: p.simpler.into(),
            picks: p.picks,
            lab: Some(Lab {
                keys: p.keys,
                labels: p.labels.map(String::from),
                material,
                product: p.product,
                priority: p.priority,
                method: "comparison".into(),
            }),
        };
        advice.validate(s)?;
        timings[attempt]["accepted"] = json!(true);
        return Ok(advice);
    }
    Err("invalid")
}

#[cfg(test)]
mod tests;
