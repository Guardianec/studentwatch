//! Teacher-facing analysis. Only bounded numerical series and coded card attributes
//! cross into Ollama. Text suggestions are hypotheses, never verified source facts.
use super::*;
use insights::{Choice, SLOTS, TOPICS};
use std::collections::{BTreeMap, VecDeque};

type Facts = BTreeMap<String, Vec<Option<u32>>>;
mod workshop;
fn studio() -> bool {
    // Only historical preview binaries use the old free-text protocol.
    !matches!(
        option_env!("POSTUP_API_ORIGIN"),
        Some("http://127.0.0.1:18511" | "http://127.0.0.1:18512")
    )
}
const REVISION: u8 = 13;
fn brief_context(model: &Model) -> u32 {
    if model.review_draft {
        3072
    } else {
        2048
    }
}

#[derive(Deserialize, PartialEq, Eq)]
struct Source {
    digest: String,
    scope: String,
    facts: Facts,
    #[serde(default)]
    choices: Vec<Choice>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Task {
    scope: String,
    query: String,
    digest: String,
    goal: String,
    capacity: Option<u32>,
}

impl Task {
    fn path(&self) -> Result<String, &'static str> {
        if !insights::hash(&self.digest) || self.capacity.is_some_and(|n| n > 10000) {
            return Err("request");
        }
        if self.scope == "report"
            && matches!(self.goal.as_str(), "confirmation" | "submissions" | "teams")
        {
            return Ok(format!("{}?{}", report::EVIDENCE, self.query));
        }
        let (kind, id) = self.scope.split_once('/').ok_or("request")?;
        if !matches!(
            (kind, self.goal.as_str()),
            ("student", "bridge" | "depth" | "access") | ("group", "reserve" | "access" | "bridge")
        ) || id.parse::<u64>().is_err()
            || (!self.query.is_empty() && !TOPICS.contains(&self.query.as_str()))
        {
            return Err("request");
        }
        Ok(format!(
            "{}{kind}/{id}/?focus={}",
            insights::EVIDENCE,
            self.query
        ))
    }

    fn instruction(&self) -> &'static str {
        match self.goal.as_str() {
            "confirmation" => "Поясни різницю між чергою подань і можливістю першого підтвердження. Вкажи, які матеріали звірити насамперед і чому.",
            "submissions" => "Поясни повторні подання до різних груп. Запропонуй звірку за ідентифікатором досягнення зі збереженням кожного рішення.",
            "teams" => "Перевір зв’язки команд і участі. Запропонуй спосіб звірити внесок. Непов’язані записи не означають нових команд.",
            "bridge" => "Запропонуй короткий міжпредметний експеримент на перетині підтвердженого напряму та іншого заявленого інтересу. Якщо досвіду немає, запитай, що спробувати.",
            "depth" => "Поглиб підтверджену практику новим, складнішим завданням. Якщо досвіду не видно, спочатку запропонуй вибір.",
            "access" => "Знизь поріг входу. Шукай варіанти для початківців, достатній час, прості матеріали і вибір ролей.",
            _ => "Поясни, чи вміщується орієнтир у місячний ліміт. Ліміт стосується тільки перевірки записів. Запропонуй одну спільну роботу з конкретним продуктом і легший варіант на завантажений місяць.",
        }
    }
}

impl Source {
    fn validate(&self) -> Result<(), &'static str> {
        if !insights::hash(&self.scope)
            || self.choices.len() > SLOTS.len()
            || self
                .choices
                .iter()
                .enumerate()
                .any(|(i, c)| !c.valid() || self.choices[..i].iter().any(|other| other.id == c.id))
        {
            return Err("invalid");
        }
        for (key, values) in &self.facts {
            let len = match key.as_str() {
                "season_records"
                | "interests_without_records"
                | "records"
                | "confirmed"
                | "without_confirmation"
                | "shares"
                | "extra_shares"
                | "multi_group_records"
                | "teams"
                | "team_participations"
                | "unlinked_team"
                | "already_confirmed_open"
                | "first_confirmation_candidates"
                | "undated" => 1,
                "closed_shares" | "recent_vs_previous" => 2,
                "thirty_day_windows" => 3,
                "review_queue" | "current_month" | "next_month" | "following_month" => 4,
                "monthly_records" => 8,
                k if TOPICS.contains(&k) => 2,
                _ => return Err("invalid"),
            };
            if values.len() != len {
                return Err("invalid");
            }
        }
        if self.facts.is_empty()
            || self.facts.get("records").is_some_and(|v| v[0] == Some(0))
            || (self.choices.is_empty() && self.facts.values().flatten().flatten().all(|n| *n == 0))
        {
            return Err("empty");
        }
        Ok(())
    }

    fn allow_plan(&self, task: &Task) -> Result<(), &'static str> {
        if studio()
            && task.scope != "report"
            && !self.facts.iter().any(|(key, v)| {
                TOPICS.contains(&key.as_str()) && v.iter().flatten().any(|n| *n > 0)
            })
        {
            return Err("empty");
        }
        if (task.goal == "reserve" && !self.facts.contains_key("current_month"))
            || (task.scope.starts_with("student/")
                && !self.facts.iter().any(|(k, v)| {
                    (k == "season_records"
                        || k == "interests_without_records"
                        || TOPICS.contains(&k.as_str()))
                        && v.iter().flatten().any(|n| *n > 0)
                }))
        {
            return Err("empty");
        }
        Ok(())
    }

    fn model_facts(&self, task: &Task) -> Value {
        let mut facts = json!({});
        for (key, values) in &self.facts {
            facts[key] = match key.as_str() {
                name if TOPICS.contains(&name) && task.scope.starts_with("student/") => {
                    json!({"напрям":topic_name(name),"заявлено":values[0]==Some(1),"підтверджено записів":values[1]})
                }
                name if TOPICS.contains(&name) => {
                    json!({"напрям":topic_name(name),"спільний інтерес":values[0],"учасників":values[1]})
                }
                "current_month" | "next_month" | "following_month" => json!({
                    "від":values[0],"орієнтир":values[1],"до":values[2],"перевірок":values[3],
                    "орієнтир понад ліміт":values[1].zip(task.capacity).map(|(central,limit)|central>limit),
                    "дефіцит за верхньою межею":values[2].zip(task.capacity).map(|(high,limit)|high.saturating_sub(limit))
                }),
                "review_queue" => {
                    let total: u64 = values.iter().flatten().map(|n| u64::from(*n)).sum();
                    json!({"на перевірці":values[0],"уточнення":values[1],"оновлено матеріали":values[2],"повторна перевірка":values[3],"відкрито подань":total,
                        "тижнів на один перегляд усіх відкритих подань":task.capacity.filter(|n|*n>0).map(|n|total.div_ceil(u64::from(n)))})
                }
                _ if values.len() == 1 => json!(values[0]),
                _ => json!(values),
            };
        }
        facts
    }

    fn cards(&self, reverse: bool) -> Vec<Value> {
        let mut cards: Vec<_> = self
            .choices
            .iter()
            .zip(SLOTS)
            .map(|(choice, slot)| {
                let mut row = json!(choice);
                row["slot"] = json!(slot);
                row
            })
            .collect();
        if reverse {
            cards.reverse();
        }
        cards
    }
}

fn topic_name(key: &str) -> &str {
    match key {
        "code" => "Програмування",
        "design" => "Дизайн",
        "nature" => "Довкілля",
        "research" => "Дослідження",
        "media" => "Медіа",
        "engineering" => "Інженерія",
        "arts" => "Мистецтво",
        "community" => "Громада",
        _ => "Інше",
    }
}

async fn read_source(
    transport: &Transport,
    path: &str,
    digest: &str,
) -> Result<Source, &'static str> {
    let response = send(transport, path, "GET", None, None).await?;
    match response.status().as_u16() {
        200 => (),
        401 | 403 => return Err("forbidden"),
        404 => return Err("report_changed"),
        _ => return Err("network"),
    }
    let data = read_json(response, 16384).await?;
    if data["digest"] != digest {
        return Err("report_changed");
    }
    if data.get("facts").is_none() {
        return Err("empty");
    }
    let source: Source = serde_json::from_value(data).map_err(|_| "invalid")?;
    source.validate()?;
    Ok(source)
}

#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Advice {
    #[serde(default, skip_deserializing, skip_serializing_if = "Option::is_none")]
    lab: Option<workshop::Lab>,
    evidence: String,
    finding: String,
    caveat: String,
    action: String,
    check: String,
    fallback: String,
    #[serde(default)]
    picks: Vec<Pick>,
}

#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Pick {
    slot: String,
    why: String,
}

impl Advice {
    fn validate(&self, source: &Source) -> Result<Vec<u64>, &'static str> {
        if let Some(lab) = &self.lab {
            return lab.validate(self, source);
        }
        let fields = [
            &self.finding,
            &self.caveat,
            &self.action,
            &self.check,
            &self.fallback,
        ];
        // Even a question can presuppose absent experience. Keep exact counts in the ledger.
        let report = source.facts.contains_key("records");
        for sentence in fields.into_iter().chain(self.picks.iter().map(|p| &p.why)) {
            let lower = sentence.to_lowercase();
            if [
                "без попереднього досвіду",
                "немає досвіду",
                "не має досвіду",
                "без жодного досвіду",
                "відсутність досвіду",
                "не має здібностей",
            ]
            .iter()
            .any(|phrase| lower.contains(phrase))
                || (report
                    && lower.split(|c: char| !c.is_alphabetic()).any(|word| {
                        matches!(
                            word,
                            "два"
                                | "дві"
                                | "двох"
                                | "двома"
                                | "три"
                                | "трьох"
                                | "трьома"
                                | "чотири"
                                | "чотирьох"
                        )
                    }))
            {
                return Err("invalid");
            }
        }
        if !source
            .facts
            .get(&self.evidence)
            .is_some_and(|v| v.iter().any(Option::is_some))
            || self.picks.len() != source.choices.len().min(2)
            || fields
                .iter()
                .enumerate()
                .any(|(i, v)| fields[..i].contains(v))
            || fields
                .into_iter()
                .chain(self.picks.iter().map(|p| &p.why))
                .any(|s| {
                    s.chars().count() > 520
                        || s.chars().filter(|c| ('а'..='я').contains(c)).count() < 5
                        || s.chars()
                            .any(|c| c.is_control() || c.is_numeric() || "<>@%".contains(c))
                        || s.contains("://")
                        || s.contains("www.")
                })
        {
            return Err("invalid");
        }
        let mut ids = Vec::new();
        for pick in &self.picks {
            let idx = SLOTS
                .iter()
                .position(|&slot| slot == pick.slot)
                .ok_or("invalid")?;
            let id = source.choices.get(idx).ok_or("invalid")?.id;
            if ids.contains(&id) {
                return Err("invalid");
            }
            ids.push(id);
        }
        Ok(ids)
    }
}

// Concrete methods are brainstorming aids, never observations about this learner.
// No activity titles, biographical text or free-form teacher prompts are interpolated.
fn workshop(source: &Source, task: &Task) -> String {
    if task.scope == "report" {
        return String::new();
    }
    let mut links = Vec::new();
    for &topic in TOPICS.iter() {
        if let Some(v) = source.facts.get(topic) {
            let name = topic_name(topic);
            let signal = match (v[0] == Some(1), v[1].is_some_and(|n| n > 0)) {
                (true, true) => "інтерес та підтвердження",
                (true, false) => "лише видимий інтерес, досвід невідомий",
                (false, true) => "є підтвердження, інтерес невідомий",
                _ => continue,
            };
            links.push(format!("{name} — {signal}"));
        }
    }
    if links.is_empty() {
        return "Без тематичних сигналів запропонуй вільний вибір. Не приписуй інтересів.".into();
    }
    format!("Сигнали {}. Придумай одну пробу за обраною метою. Для поглиблення надай перевагу темі з обома сигналами. Для поєднання візьми новий інтерес і підтверджений напрям. Працюй без спеціального обладнання, інтернету, запису голосів чи імен. Дозволь відмовитися. В action опиши, як зібрати і перетворити матеріал, у check дай тест, який може не пройти. У fallback залиш найпростішу версію тієї самої ідеї на папері. Не передбачай результат експерименту.",links.join(", "))
}

fn payload(
    model: &Model,
    task: &Task,
    source: &Source,
    draft: Option<&Advice>,
    retry: bool,
) -> Value {
    let preferred: &[&str] = match task.goal.as_str() {
        "confirmation" => &[
            "already_confirmed_open",
            "first_confirmation_candidates",
            "review_queue",
            "without_confirmation",
        ],
        "submissions" => &["multi_group_records", "extra_shares", "shares"],
        "teams" => &["teams", "team_participations", "unlinked_team"],
        "reserve" if source.facts.contains_key("current_month") => {
            &["current_month", "next_month", "following_month"]
        }
        _ => &[],
    };
    let thematic = task.scope.starts_with("student/")
        && source
            .facts
            .iter()
            .any(|(k, v)| TOPICS.contains(&k.as_str()) && v.iter().flatten().any(|n| *n > 0));
    let priority = |key: &str, v: &[Option<u32>]| {
        if !thematic || !TOPICS.contains(&key) {
            return false;
        }
        if !task.query.is_empty() {
            return key == task.query;
        }
        match task.goal.as_str() {
            "depth" => v[0] == Some(1) && v[1].is_some_and(|n| n > 0),
            "bridge" | "access" => v[0] == Some(1) && v[1] == Some(0),
            _ => false,
        }
    };
    let targeted = source.facts.iter().any(|(k, v)| priority(k, v));
    let keys: Vec<_> = source
        .facts
        .iter()
        .filter(|(k, v)| {
            (!targeted || priority(k, v))
                && (!thematic
                    || (TOPICS.contains(&k.as_str()) && v.iter().flatten().any(|n| *n > 0)))
                && (preferred.is_empty() || preferred.contains(&k.as_str()))
                && v.iter().any(Option::is_some)
        })
        .map(|(key, _)| key)
        .collect();
    let keys = if keys.is_empty() {
        source.facts.keys().collect()
    } else {
        keys
    };
    let count = source.choices.len().min(2);
    let mut schema = json!({"type":"object","additionalProperties":false,
        "properties":{"evidence":{"type":"string","enum":keys}},
        "required":["evidence","finding","caveat","action","check","fallback"]});
    for key in ["finding", "caveat", "action", "check", "fallback"] {
        schema["properties"][key] = json!({"type":"string"});
    }
    let mut cards = String::new();
    if count > 0 {
        schema["properties"]["picks"] = json!({"type":"array","minItems":count,"maxItems":count,
            "items":{"type":"object","additionalProperties":false,"required":["slot","why"],
            "properties":{"slot":{"type":"string","enum":&SLOTS[..source.choices.len()]},"why":{"type":"string"}}}});
        schema["required"]
            .as_array_mut()
            .unwrap()
            .push(json!("picks"));
        cards=format!("Обери різні картки ({count}) за відповідністю меті. У picks для кожного slot напиши коротко why — конкретну користь формату або компроміс. Поясни лише за темою й форматом, без припущень про ресурси або попередню участь. Не вигадуй умов. days — днів до дедлайну, максимум шістдесят. Порядок довільний. {}",json!(source.cards(draft.is_some() || retry)));
    }
    let context = if task.scope == "report" {
        "Звіт. records — унікальні досягнення, shares — подання до груп. Одне досягнення може мати різні рішення в групах. review_queue — відкриті подання, closed_shares — [чинні, відхилені]. teams — результати команд, team_participations — пари учасник-команда. Ліміт подань за тиждень без нових надходжень. already_confirmed_open — відкриті подання записів з чинним підтвердженням в іншій групі. first_confirmation_candidates — унікальні записи з відкритим поданням без жодного підтвердження. Не прогнозуй автоматичного підтвердження. Розглядай лише відфільтрований зріз. Якщо показник нульовий, запропонуй перевірити фільтр. Не називай кількостей навіть словами. В action назви колонки таблиці звірки. В check дай умову виявлення помилки саме в цих колонках, без очікування нових даних."
    } else if task.scope.starts_with("student/") {
        "Учень. season_records — підтверджені записи за навчальний рік, thirty_day_windows — три періоди по тридцять днів від давнішого. Інтерес без записів — нагода для проби. Сформулюй finding як відкрите запитання за напрямом evidence. Досвід поза записами невідомий. Не пиши про відсутність досвіду. Не приписуй досвіду, якщо кількість підтверджень нуль. Запропонуй учню вибір."
    } else {
        "Група. monthly_records — кількість підтверджених записів за повні місяці від давнішого. recent_vs_previous — [попередні три місяці, останні три]. current_month, next_month, following_month — оцінки навантаження за коротким рядом. У finding обговори резерв або дефіцит місць для перевірки записів. Перевір верхню межу для кожного місяця. Без оцінок не прогнозуй. Не роби висновків про окремих учнів."
    };
    let mut prompt=format!("Допоможи вчителю спланувати роботу за штучними даними. {context}
Мета: {}. null — дані недоступні. Факти: {}. Ліміт: {}. {cards}
Виведи JSON. Пиши природною українською, до п'ятнадцяти слів на поле. Жодних цифр, відсотків, імен, кодів або англіцизмів у реченнях. Числа показано окремо.
evidence — ключ головного факту. finding — коротке запитання вчителю, яке рішення варто обговорити з огляду на evidence. Не стверджуй фактів чи закономірностей. caveat — коротке запитання вчителя для перевірки іншого пояснення. action — запропонуй практичне завдання на тиждень з конкретним результатом. check — як перевірити саме цей результат на наступній зустрічі. fallback — чим спростити саме це завдання у разі труднощів. Не вигадуй фактів, причин, здібностей чи оцінок. Уникай загальних фраз.",task.instruction(),source.model_facts(task),json!(task.capacity));
    if let Some(first) = draft {
        prompt.push_str(&format!("\nПеревір чернетку за вихідними фактами. Переглянь вибір незалежно від порядку. Виправ домисли. Перевір, чи finding є запитанням за evidence. Чи можна перевірити створене в action саме за допомогою check? Якщо ні, заміни check. Не припускай наявності обладнання. Залиш тільки поліпшений JSON без цифр у реченнях. Чернетка: {}",json!(first)));
    }
    if task.scope != "report" {
        prompt.push_str("\n");
        prompt.push_str(&workshop(source, task));
    }
    if retry {
        prompt.push_str("\nUse ONLY Ukrainian sentences without any digits. Choose different slot codes. Be brief.");
    }
    json!({"model":model.name,"prompt":prompt,"format":schema,"stream":false,"think":false,"keep_alive":"2m",
        "options":{"temperature":0.2,"seed":if retry{71}else{19},"num_ctx":if model.review_draft{6144}else{4096},"num_predict":900}})
}

async fn generate(
    runtime: &mut Runtime,
    timings: &mut Vec<Value>,
    model: &Model,
    task: &Task,
    source: &Source,
) -> Result<Advice, &'static str> {
    if studio() {
        return workshop::create(runtime, timings, model, task, source).await;
    }
    let mut draft = None;
    for pass in 0..2 {
        let request = payload(
            model,
            task,
            source,
            draft.as_ref(),
            pass == 1 && draft.is_none(),
        );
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
        timings.push(json!({"load_ns":body["load_duration"],"prompt_ns":body["prompt_eval_duration"],
            "eval_ns":body["eval_duration"],"prompt_tokens":body["prompt_eval_count"],"tokens":body["eval_count"],
            "total_ns":body["total_duration"],"reason":body["done_reason"],"accepted":false}));
        if body["model"] != model.name || body["done"] != true {
            return Err("invalid");
        }
        if body["done_reason"] == "stop" {
            if let Ok(answer) =
                serde_json::from_str::<Advice>(body["response"].as_str().unwrap_or(""))
            {
                if answer.validate(source).is_ok() {
                    timings[pass]["accepted"] = json!(true);
                    if pass == 1 || !model.review_draft {
                        return Ok(answer);
                    }
                    draft = Some(answer);
                }
            }
        }
    }
    draft.ok_or("invalid")
}

#[derive(Default)]
pub(super) struct Cache(VecDeque<(Value, Advice)>);

// Reuse only the same checked model and the same authorized snapshot for what-if changes.
pub(super) struct Warm {
    key: Value,
    until: std::time::Instant,
    runtime: Runtime,
}

fn park(analysis: &Analysis, key: Value, runtime: Runtime) {
    let ttl = Duration::from_secs(60);
    let until = std::time::Instant::now() + ttl;
    if let Ok(mut slot) = analysis.warm.lock() {
        *slot = Some(Warm {
            key,
            until,
            runtime,
        });
    }
    let weak = std::sync::Arc::downgrade(&analysis.warm);
    tauri::async_runtime::spawn(async move {
        time::sleep(ttl).await;
        if let Some(slot) = weak.upgrade() {
            if let Ok(mut live) = slot.lock() {
                if live
                    .as_ref()
                    .is_some_and(|w| w.until <= std::time::Instant::now())
                {
                    live.take();
                }
            }
        }
    });
}

#[derive(Serialize)]
pub struct Brief {
    warm: bool,
    passes: Vec<Value>,
    digest: String,
    advice: Advice,
    choices: Vec<u64>,
    cached: bool,
}

#[tauri::command]
pub async fn local_brief(
    transport: State<'_, Transport>,
    analysis: State<'_, Analysis>,
    task: Task,
    model_index: usize,
) -> Result<Brief, &'static str> {
    let path = task.path()?;
    let _operation = analysis.operation.try_lock().map_err(|_| "busy")?;
    let (tx, rx) = oneshot::channel();
    *analysis.cancellation.lock().map_err(|_| "busy")? = Some(tx);
    let result = run_brief(&transport, &analysis, task, model_index, path, rx).await;
    *analysis.cancellation.lock().map_err(|_| "busy")? = None;
    result
}

async fn run_brief(
    transport: &Transport,
    analysis: &Analysis,
    task: Task,
    model_index: usize,
    path: String,
    mut cancel: oneshot::Receiver<()>,
) -> Result<Brief, &'static str> {
    let origin = transport.connection.lock().await.origin.clone();
    let source = read_source(transport, &path, &task.digest).await?;
    source.allow_plan(&task)?;
    let model = MODELS.get(model_index).ok_or("model_missing")?;
    let store = analysis.models();
    let installed = store.clone();
    let (exe, version) = tauri::async_runtime::spawn_blocking(move || {
        let (exe, version) = ollama()?;
        check_requirements(model, version, available_ram())?;
        match availability(&installed, user_models().as_deref(), model) {
            "ready" | "installed" => Ok((exe, version)),
            "invalid" => Err("integrity"),
            _ => Err("model_missing"),
        }
    })
    .await
    .map_err(|_| "runtime")??;
    let key = json!([
        REVISION,
        origin.as_str(),
        source.scope,
        source.digest,
        task.goal,
        task.capacity,
        model.manifest_hash,
        version
    ]);
    let prior = analysis
        .briefs
        .lock()
        .map_err(|_| "busy")?
        .0
        .iter()
        .find(|(k, _)| k == &key)
        .map(|(_, v)| v.clone());
    if cancel.try_recv().is_ok() {
        return Err("cancelled");
    }
    let cached = prior.is_some();
    let runtime_key = json!([
        origin.as_str(),
        source.scope,
        source.digest,
        model.manifest_hash,
        version
    ]);
    let mut resident = analysis
        .warm
        .lock()
        .map_err(|_| "busy")?
        .take()
        .filter(|w| w.key == runtime_key && w.until > std::time::Instant::now())
        .map(|w| w.runtime);
    if let Some(live) = &mut resident {
        if !matches!(live.process.try_wait(), Ok(None)) {
            resident = None;
        }
    }
    let warm = resident.is_some() && !cached;
    let mut passes = Vec::new();
    cancellable(cancel, async {
        let advice = if let Some(value) = prior {
            value
        } else {
            let storage = analysis.storage_lock()?;
            // Keep the file lock through hashing even if the caller cancels the wait.
            let _guard = if resident.is_none() {
                let check = store.clone();
                let lock = tauri::async_runtime::spawn_blocking(move || {
                    prepare_model(&check, model).map(|_| storage)
                })
                .await
                .map_err(|_| "runtime")??;
                let runtime =
                    Runtime::start(&exe, &analysis.root, &store, model.min_ollama).await?;
                if runtime.version != Some(version) {
                    return Err("runtime");
                }
                resident = Some(runtime);
                lock
            } else {
                storage
            };
            generate(
                resident.as_mut().ok_or("runtime")?,
                &mut passes,
                model,
                &task,
                &source,
            )
            .await?
        };
        let choices = advice.validate(&source)?;
        if read_source(transport, &path, &task.digest).await? != source
            || transport.connection.lock().await.origin != origin
        {
            return Err("report_changed");
        }
        if !cached {
            let mut cache = analysis.briefs.lock().map_err(|_| "busy")?;
            if cache.0.len() >= 24 {
                cache.0.pop_front();
            }
            cache.0.push_back((key, advice.clone()));
        }
        if let Some(live) = resident.take() {
            park(analysis, runtime_key, live);
        }
        Ok(Brief {
            warm,
            passes,
            digest: task.digest,
            advice,
            choices,
            cached,
        })
    })
    .await
}

#[cfg(test)]
mod https_test;
#[cfg(test)]
mod pilot;

#[cfg(test)]
mod tests {
    use super::*;

    fn example() -> (Task, Source) {
        let task = Task {
            scope: "student/09876543".into(),
            query: String::new(),
            digest: "a".repeat(64),
            goal: "bridge".into(),
            capacity: None,
        };
        let source=serde_json::from_value(json!({
            "scope":"b".repeat(64),"digest":task.digest,
            "facts":{"season_records":[3],"thirty_day_windows":[0,2,1],"interests_without_records":[1],"code":[1,2],"nature":[1,0],"design":[1,1]},
            "choices":[
            {"id":987654321,"topics":["nature","code"],"declared":["nature","code"],"recorded":["code"],"explore":["nature"],"format":"fieldwork","beginner":true,"days":18},
            {"id":123456789,"topics":["design"],"declared":["design"],"recorded":["design"],"explore":[],"format":"workshop","beginner":false,"days":8}]
        })).unwrap();
        (task, source)
    }

    #[test]
    fn no_personalization_or_forecast_without_visible_signals() {
        let (mut task, mut source) = example();
        source.facts.clear();
        source.facts.insert("season_records".into(), vec![Some(0)]);
        assert!(source.allow_plan(&task).is_err());
        source.facts.insert("code".into(), vec![Some(1), Some(0)]);
        assert!(source.allow_plan(&task).is_ok());
        task.scope = "group/1".into();
        task.goal = "reserve".into();
        assert!(source.allow_plan(&task).is_err());
    }

    #[test]
    fn strict_inputs_and_slot_mapping() {
        let (mut task, mut source) = example();
        source.validate().unwrap();
        assert!(task.path().is_ok());
        let prompt = payload(&MODELS[2], &task, &source, None, false).to_string();
        for hidden in [
            &task.scope,
            &source.scope,
            &source.digest,
            "987654321",
            "123456789",
        ] {
            assert!(!prompt.contains(hidden));
        }
        assert_eq!(source.cards(true)[0]["slot"], "B");
        let ideas = workshop(&source, &task);
        assert!(ideas.contains("Довкілля") && ideas.contains("Програмування"));
        assert!(!ideas.contains("Інженерія"));
        let mut a:Advice=serde_json::from_value(json!({"evidence":"code","finding":"Тестовий огляд","caveat":"Чи є інші записи?","action":"Скласти карту","check":"Звірити звіт","fallback":"Змінити напрям","picks":[{"slot":"B","why":"Майстерня"},{"slot":"A","why":"Польова проба"}]})).unwrap();
        assert_eq!(a.validate(&source).unwrap(), [123456789, 987654321]);
        a.picks[0].slot = "A".into();
        assert!(a.validate(&source).is_err());
        a.picks[0].slot = "B".into();
        a.finding = "Почати без попереднього досвіду?".into();
        assert!(a.validate(&source).is_err());
        a.finding = "Прогноз 99%".into();
        assert!(a.validate(&source).is_err());
        task.query = "code&focus=private".into();
        assert!(task.path().is_err());
        source.facts.insert("free text".into(), vec![Some(3)]);
        assert!(source.validate().is_err());
    }

    #[test]
    #[ignore = "explicit local smoke test of installed 4B and 9B only"]
    fn installed_briefs() {
        tauri::async_runtime::block_on(async {
            let (exe, version) = ollama().unwrap();
            let root = env::temp_dir().join(format!("postup-smoke-{}", std::process::id()));
            fs::create_dir_all(&root).unwrap();
            let store = user_models().unwrap();
            for model in &MODELS[1..] {
                if model_manifest(&store, model).is_err() {
                    continue;
                }
                check_requirements(model, version, available_ram()).unwrap();
                verify_model(&store, model).unwrap();
                let (task, source) = example();
                let mut runtime = Runtime::start(&exe, &root, &store, model.min_ollama)
                    .await
                    .unwrap();
                let start = std::time::Instant::now();
                let result = generate(&mut runtime, &mut Vec::new(), model, &task, &source)
                    .await
                    .unwrap();
                println!("{} {:?} {}", model.name, start.elapsed(), json!(result));
            }
        });
    }
}
