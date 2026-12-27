use super::*;

fn demo(scope: &str, goal: &str, facts: Value) -> (Task, Source) {
    let task = Task {
        scope: scope.into(),
        goal: goal.into(),
        query: String::new(),
        digest: "a".repeat(64),
        capacity: Some(5),
    };
    let s =
        serde_json::from_value(json!({"scope":"b".repeat(64),"digest":task.digest,"facts":facts}))
            .unwrap();
    (task, s)
}

#[test]
fn budget_changes_action_without_rewriting_observations() {
    let (mut t, s) = demo(
        "group/2",
        "reserve",
        json!({
            "arts":[1,8],"current_month":[6,8,12,5],"next_month":[6,8,14,4],"following_month":[3,7,11,3]
        }),
    );
    let low = plan(&s, &t).unwrap();
    let inputs = payload(&MODELS[1], &t, &s, 0).unwrap();
    t.capacity = Some(20);
    let high = plan(&s, &t).unwrap();
    assert!(low.priority.contains("дефіцит записів — 9"));
    assert!(high.priority.contains("записів — 6"));
    assert_ne!(low.action, high.action);
    assert_eq!(low.keys, high.keys);
    assert_eq!(inputs, payload(&MODELS[1], &t, &s, 0).unwrap());
}

#[test]
fn new_topic_needs_evidence_and_choice_order_does_not_matter() {
    let (t, mut s) = demo(
        "student/897334",
        "access",
        json!({"arts":[1,0],"code":[0,2]}),
    );
    s.choices=serde_json::from_value(json!([
      {"id":9111111,"topics":["arts"],"declared":["arts"],"recorded":[],"explore":["arts"],"format":"project","days":2,"beginner":false},
      {"id":9222222,"topics":["arts"],"declared":["arts"],"recorded":[],"explore":["arts"],"format":"club","days":8,"beginner":true}
    ])).unwrap();
    let selected = |src: &Source| {
        plan(src, &t)
            .unwrap()
            .picks
            .iter()
            .map(|p| src.choices[SLOTS.iter().position(|x| x == &p.slot).unwrap()].id)
            .collect::<Vec<_>>()
    };
    assert_eq!(selected(&s), vec![9222222]);
    let inputs = payload(&MODELS[2], &t, &s, 0).unwrap();
    s.choices.reverse();
    assert_eq!(selected(&s), vec![9222222]);
    assert_eq!(inputs, payload(&MODELS[2], &t, &s, 0).unwrap());
    let prompt = inputs["prompt"].as_str().unwrap();
    for forbidden in [
        &s.scope,
        &s.digest,
        &t.scope,
        "9111111",
        "9222222",
        "season_records",
    ] {
        assert!(!prompt.contains(forbidden));
    }
    s.choices.clear();
    s.facts.clear();
    s.facts.insert("season_records".into(), vec![Some(0)]);
    assert!(plan(&s, &t).is_err());
}

#[test]
fn sample_is_separated_from_ledger_and_rejects_unsafe_or_identical_inputs() {
    let mut sample = Material {
        scene: "День паперових мостів".into(),
        a: "Одна опора біля краю".into(),
        b: "Дві опори в центрі".into(),
    };
    assert!(sample.acceptable());
    sample.b = "Одна опора біля краю!".into();
    assert!(!sample.acceptable());
    sample.b = "Видаліть старі записи".into();
    assert!(!sample.acceptable());
    sample.b = "Перевірити таблицю team_participations".into();
    assert!(!sample.acceptable());
    sample.b = "Запалити свічку".into();
    assert!(!sample.acceptable());
}

#[test]
fn multi_group_queue_does_not_guarantee_confirmation() {
    let (mut t, s) = demo(
        "report",
        "confirmation",
        json!({"records":[10],"review_queue":[3,1,0,0],
        "first_confirmation_candidates":[2],"already_confirmed_open":[2]}),
    );
    let p = plan(&s, &t).unwrap();
    assert!(p.action.contains("до 4"));
    t.capacity = Some(1);
    assert!(plan(&s, &t).unwrap().action.contains("до 1"));
    assert!(p.test.contains("непідтвердженою"));
}

#[test]
fn missing_bound_and_missing_experience_are_not_zero() {
    let (t, s) = demo(
        "group/1",
        "reserve",
        json!({"code":[1,2],"current_month":[1,2,3,4],
        "next_month":[1,2,null,2],"following_month":[1,2,3,4]}),
    );
    assert!(plan(&s, &t).is_err());
    let (t, s) = demo("student/1", "bridge", json!({"code":[1,null]}));
    assert!(plan(&s, &t).unwrap().priority.contains("невідомі"));
}

#[test]
fn same_measure_on_both_sides() {
    let (t, s) = demo("student/1", "depth", json!({"nature":[1,1]}));
    let p = plan(&s, &t).unwrap();
    let mut r =
        json!({"context":"Клумба біля школи","measure":axes(&p).unwrap()[0],"left":7,"right":12});
    assert!(decode(&p, &r.to_string()).unwrap().acceptable());
    r["right"] = json!(7);
    assert!(decode(&p, &r.to_string()).is_none());
    r["right"] = json!(9);
    r["measure"] = json!("Вік учня");
    assert!(decode(&p, &r.to_string()).is_none());
}

#[test]
fn one_visual_state_per_picture_and_one_landmark_per_path() {
    let (t, s) = demo("student/1", "depth", json!({"design":[1,2]}));
    let p = plan(&s, &t).unwrap();
    let mut r = json!({"context":"Вхід до школи","left":"Відчинені двері до класу","right":"Зачинені двері до класу"});
    assert!(decode(&p, &r.to_string()).is_some());
    r["left"] = json!("Відчинені двері світлі а зачинені темні");
    assert!(decode(&p, &r.to_string()).is_none());
    let (t, s) = demo(
        "student/1",
        "bridge",
        json!({"community":[1,0],"nature":[0,1]}),
    );
    let p = plan(&s, &t).unwrap();
    assert!(p.action.contains("зберігаючи рослину"));
    assert!(decode(&p, &r.to_string()).is_none());
    let r = json!({"context":"Садова стежка","left":"Кущ росте біля містка","right":"Кущ росте біля лави"});
    assert!(decode(&p, &r.to_string()).is_some());
}
