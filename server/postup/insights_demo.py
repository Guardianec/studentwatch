from datetime import date, datetime, timedelta
from uuid import uuid4

from django.utils import timezone

from .insights import TOPICS, month_before
from .models import (AcademicProfile, Achievement, AchievementEvent, AchievementShare, Competition,
                     CompetitionCategory, Membership, Opportunity, StudyGroup, User)


def seed_insights(password, today=None, *, expanded=False):
    today = today or timezone.localdate()
    season = date(today.year - (today.month < 9), 9, 1)

    def account(login, name, role):
        return User.objects.create_user(username=login, password=password, full_name=name, role=role)

    teacher = account("demo-insights", "Олена Левада", User.Role.TEACHER)
    cohort = StudyGroup.objects.create(owner=teacher, name="Майстерня «Обрій»", year=season.year,
                                       description="Синтетичний сценарій для планування спільних активностей.")
    small = StudyGroup.objects.create(owner=teacher, name="Мала студія «Іскра»", year=season.year)
    memberships = {}

    def pupil(login, name, interests):
        student = account(login, name, User.Role.STUDENT)
        AcademicProfile.objects.create(student=student, school="Демо-ліцей", grade="9 клас", interests=interests)
        memberships[student.pk] = Membership.objects.create(group=cohort, student=student, status="approved")
        return student

    lina = pupil("demo-lina", "Ліна Берест", ["Програмування", "Графічний дизайн", "Екологія"])
    taras = pupil("demo-taras", "Тарас Гай", ["Не цікавить програмування", "Дослідження"])
    ira = pupil("demo-ira", "Іра Ластівка", [])
    for student in (ira, taras):
        Membership.objects.create(group=small, student=student, status="approved")

    names = ["Ада Лісова", "Богдан Сокіл", "Віра Діброва", "Гліб Степовий", "Дана Вітрова", "Євген Явір",
             "Злата Озерна", "Ілля Верес", "Кіра Світла", "Лев Камінь", "Міла Весняна", "Назар Клен",
             "Остап Ранок", "Рута Ясна", "Софія Луг", "Степан Край", "Тея Полісся"]
    members = [pupil(f"demo-horizon-{index:02}", name, ["Програмування"] if index < 6
                     else ["Довкілля"] if index < 12 else []) for index, name in enumerate(names)]
    catalog_names = {"code": "Майстерня алгоритмів", "design": "Візуальна афіша",
                     "nature": "Спостереження за шкільним подвір’ям", "research": "Пошукова лабораторія",
                     "media": "Аудіоісторія мікрорайону", "engineering": "Модель безпечного переходу",
                     "arts": "Графічна серія «Ритм міста»", "community": "Мапа шкільних ініціатив"}
    competitions = {}
    for key, (title, _) in TOPICS.items():
        if not expanded and key not in ("code", "design", "nature", "research"):
            continue
        category = CompetitionCategory.objects.create(slug=f"insight-{key}", name=title)
        competitions[key] = Competition.objects.create(slug=f"insight-record-{key}", name=catalog_names[key], category=category)

    def record(student, key, day, verified=True, *, title=None):
        competition = competitions[key]
        if title:
            competition = Competition.objects.create(slug=f"insight-{student.username}-{day:%Y%m%d}-{key}",
                                                     name=title, category=competition.category)
        achievement = Achievement.objects.create(id=uuid4(), owner=student, competition=competition,
                                                 starts_on=day, academic_year=day.year - (day.month < 9),
                                                 status="submitted", version=1, submission_count=1)
        decision = AchievementEvent.objects.create(actor=teacher, achievement_id=achievement.pk, version=1,
                                                   action="verified", group=cohort, details={"basis": "known"}) if verified else None
        return AchievementShare.objects.create(
            achievement=achievement, membership=memberships[student.pk], submitted_at=timezone.now(),
            status="verified" if verified else "submitted", decision=decision,
        )

    for student, key, days in ((lina, "code", 54), (lina, "code", 34), (lina, "design", 12),
                               (taras, "nature", 22), (taras, "research", 6)):
        record(student, key, max(season, today - timedelta(days=days)))
    record(lina, "nature", today, verified=False)
    if expanded:
        for login, name, interests, history in (
            ("marta", "Марта Синиця", ["Подкасти", "Біологія", "Дослідження", "Записи звуків після дощу"],
             [("media", "Епізод «Шкільний сад на слух»"), ("research", "Порівняння трьох повідомлень про міських птахів"),
              ("design", "Обкладинка для радіощоденника")]),
            ("marko", "Марко Чумак", ["Робототехніка", "Програмування", "Учнівське самоврядування"],
             [("engineering", "Паперовий прототип підйомника"), ("code", "Таймер для шкільної бібліотеки"),
              ("code", "Симуляція руху в коридорі")]),
            ("solomiia", "Соломія Гайдук", ["Ілюстрація"],
             [("arts", "Комікс «Вікна в сутінках»"), ("arts", "Графічна серія у двох кольорах")]),
            ("denys", "Денис Горобець", ["Програмування"],
             [("code", "Вікторина з розгалуженими запитаннями"), ("code", "Гра «Лабіринт 5×5»")]),
            ("yaryna", "Ярина Садова", ["Волонтерство"], []),
            ("nazar", "Назар Вовк", ["Довкілля"], [("nature", "Тижневий журнал спостережень за каштаном")]),
        ):
            student = pupil(f"demo-activity-{login}", name, interests)
            for pos, (key, title) in enumerate(history, 1):
                record(student, key, max(season, today - timedelta(days=pos * 9)), title=title)
    volumes = (7, 9, 8, 11, 8, 12, 9, 13)
    for offset, volume in enumerate(volumes):
        month = month_before(today, len(volumes) - offset)
        owners = [(members[(offset + index) % 6], "code") for index in range(3)] + [
            (members[6 + (offset + index) % 6], "nature") for index in range(3)]
        for index in range(volume):
            student, key = owners[index % len(owners)]
            record(student, key, month + timedelta(days=4 + index))

    def opportunity(title, form, tags, days, source, step, *, group=False, beginner=False, verified=True, available=True):
        start = today + timedelta(days=days)
        return Opportunity.objects.create(
            teacher=teacher, title=title, format=form, audience="group" if group else "student", tags=tags,
            starts_on=start, deadline=start - timedelta(days=2), source="Демо-каталог «Обрій» · " + source,
            conditions="Початковий рівень. Достатньо 30 хв і матеріалів зі шкільної майстерні." if beginner
            else "Потрібен короткий задум. Матеріали надає шкільна майстерня.",
            next_step=step, beginner=beginner, available=available,
            verified_at=timezone.make_aware(datetime.combine(today, datetime.min.time())) if verified else None,
        )

    opportunity("Мапа тіні на шкільному подвір’ї", "Польова проба", ["nature", "design"], 9, "картка O-01",
                "Обрати одну ділянку й зробити два спостереження в різний час дня.", beginner=True)
    opportunity("Алгоритм для візуальної історії", "Мініпроєкт", ["code", "design"], 14, "картка O-02",
                "Зробити чернетку одного екрана й описати правило переходу між станами.")
    opportunity("Від запитання до короткого досліду", "Майстерня", ["research", "nature"], 12, "картка O-03",
                "Сформулювати одне запитання й узгодити спосіб зібрати три спостереження.", beginner=True)
    opportunity("Відкритий стіл проб", "Відкрита зустріч", [], 6, "картка O-04",
                "Запропонувати обрати один із трьох коротких стартових наборів.", beginner=True)
    opportunity("Зимовий спринт із програмування", "Спринт", ["code"], -3, "картка O-05",
                "Підготувати рішення завдання.")
    opportunity("Закритий набір до фотолабораторії", "Гурток", ["design"], 8, "картка O-06",
                "Звірити список матеріалів.", available=False)
    opportunity("Мікролабораторія сторітелінгу", "Гурток", ["design"], 15, "картка O-07",
                "Звірити програму та час зустрічі перед підтвердженням.", verified=False)
    opportunity("Обсерваторія подвір’я у двох майстернях", "Спільний проєкт", ["code", "nature"], 11, "картка G-01",
                "Запропонувати дві ролі за вибором: спостереження на місці або візуалізація зібраних даних.",
                group=True, beginner=True)
    opportunity("День коротких питань", "Станції", [], 16, "картка G-02",
                "Підготувати дві стартові станції й дозволити учням обрати одну.", group=True, beginner=True)
    opportunity("Візуалізація даних подвір’я", "Майстерня даних", ["code"], 15, "картка G-03",
                "Почати зі спільного прикладу діаграми й запросити групу обрати дані для порівняння.", group=True)
    opportunity("Станція сезонних спостережень", "Польова зустріч", ["nature"], 18, "картка G-04",
                "Запропонувати дві точки спостереження й погодити однаковий спосіб запису.", group=True, beginner=True)
    if expanded:
        seed_activity_cards(opportunity)
    return {"teacher": teacher, "group": cohort, "small": small, "lina": lina, "taras": taras, "ira": ira}


def seed_activity_cards(opportunity):
    ideas = (
        ("Датчик для мінітеплиці", "Мініпроєкт", "code engineering nature", False, "Вибрати показник і намалювати схему його вимірювання."),
        ("Світлофор на столі", "Спринт", "code engineering", True, "Скласти правила перемикання трьох кольорів і перевірити їх у симуляторі."),
        ("Невидимі дані подвір’я", "Виставка", "code design nature", False, "Обрати три спостереження й намітити для них різні візуальні позначення."),
        ("Гра з трьома кімнатами", "Майстерня", "code", True, "Намалювати три кімнати та записати умову переходу між ними."),
        ("Музичний секвенсор", "Мініпроєкт", "code arts", False, "Закодувати восьмитактовий ритм і дати іншому учню змінити один параметр."),
        ("Код для шкільної бібліотеки", "Гурток", "code community", True, "Скласти чернетку пошуку за двома полями на штучних книжкових даних."),
        ("Мапа доступних маршрутів", "Польова проба", "engineering community design", False, "Позначити на шкільному плані три маршрути й сформулювати критерії доступності."),
        ("Звуки одного дерева", "Польова проба", "media nature", True, "Записати короткий звуковий фон без розмов і занотувати умови спостереження."),
        ("Подкаст із перевіркою фактів", "Майстерня", "media research", False, "Виписати два публічні джерела й визначити одне твердження для звірки."),
        ("Три зміни одного двору", "Мініпроєкт", "media community research", False, "Побудувати план епізоду на публічних джерелах і підписати час кожної зміни."),
        ("Етикетки для гербарію", "Виставка", "nature design", True, "Зробити макет етикетки для трьох ілюстрацій поширених рослин."),
        ("Де зникає вода після дощу", "Польова проба", "nature research", True, "Вибрати дві безпечні ділянки й погодити час повторного спостереження."),
        ("Птахи біля шкільного вікна", "Гурток", "nature", True, "Підготувати просту таблицю для двох десятихвилинних спостережень."),
        ("Картка міського дерева", "Майстерня", "nature", True, "Створити картку за ознаками з навчального визначника."),
        ("Тест паперових мостів", "Майстерня", "engineering research", True, "Зібрати два паперові зразки й узгодити однакове навантаження."),
        ("Поворотний тримач для олівців", "Мініпроєкт", "engineering", False, "Зробити креслення тримача й перевірити, чи модель стоїть рівно."),
        ("Ланцюжок механізмів", "Гурток", "engineering", True, "Показати, як один паперовий важіль запускає наступний."),
        ("Коробка з одного аркуша", "Спринт", "engineering design", True, "Намітити згини й спочатку скласти прототип із чернеткового паперу."),
        ("Мінімузей шкільних речей", "Виставка", "arts design community", True, "Обрати три предмети шкільної майстерні та створити для них підписи."),
        ("Графічна історія без слів", "Мініпроєкт", "arts", True, "Зробити ескіз із трьох кадрів, у яких змінюється одна деталь."),
        ("П’ять способів намалювати рух", "Майстерня", "arts", True, "Намалювати той самий жест лінією, плямою й силуетом."),
        ("Ритм газетного розвороту", "Спринт", "arts design media", False, "Зібрати один розворот із заголовком, ілюстрацією та підписами."),
        ("Звукова листівка", "Гурток", "arts media", True, "Записати три безособові звуки й розмістити їх у короткій композиції."),
        ("Типографічна мапа корпусу", "Майстерня", "design", True, "Накреслити піктограми для двох приміщень і запропонувати спосіб перевірити читабельність."),
        ("Інструкція в чотирьох ілюстраціях", "Мініпроєкт", "design arts", True, "Перетворити короткий процес на чотири послідовні зображення."),
        ("Шкільна полиця обміну", "Майстерня", "community", True, "Накреслити схему полиці й погодити правила для пробного тижня."),
        ("День лагодження речей", "Станції", "community engineering", True, "Зібрати перелік безпечних завдань і вибрати місце для столу майстерні."),
        ("Добровільна мапа шкільних ідей", "Мініпроєкт", "community design", False, "Макетувати анонімну дошку, на якій можна залишити ідею для школи."),
        ("Підбірка відкритих книжок", "Гурток", "community media", True, "Підібрати три джерела з відкритими ліцензіями та підписати авторство."),
        ("Спостереження без зайвих слів", "Майстерня", "research", True, "Порівняти два формати нотаток за одним спостереженням."),
        ("Мініогляд трьох джерел", "Мініпроєкт", "research", False, "Задати однакові критерії для трьох публічних джерел та заповнити таблицю."),
        ("Дані для плаката", "Виставка", "research design", True, "Вибрати один показник із відкритого набору й підписати його джерело та дату."),
        ("Польові фото без людей", "Польова проба", "media nature research", True, "Зробити три фото рослин із тієї самої точки та додати час знімання."),
        ("Вечір відкритих чернеток", "Відкрита зустріч", "", True, "Вибрати папір, конструктор або шаблон короткої розповіді."),
        ("Година мініекспериментів", "Станції", "", True, "Відвідати одну стартову станцію на власний вибір і записати запитання."),
        ("Два датчики, два спостереження", "Спільний проєкт", "code nature engineering", True, "Розподілити ролі між збором спостережень, налаштуванням і графіками."),
        ("Виставка сезонних вимірювань", "Виставка", "nature design research", False, "Погодити спільну шкалу для трьох графіків і вказати дати спостережень."),
        ("Класна дошка даних", "Майстерня даних", "code research", True, "Зробити одну спільну діаграму на пробному наборі даних."),
        ("День турботи про подвір’я", "Станції", "nature community", True, "Дати учням вибір між мапою, спостереженням і підготовкою матеріалів."),
        ("Жива мапа локацій", "Спільний проєкт", "code community media", False, "Створити прототип мапи на синтетичних точках і визначити роль кожної станції."),
    )
    for index, (title, form, tags, beginner, step) in enumerate(ideas, 1):
        opportunity(title, form, tags.split(), 8 + index % 25, f"картка A-{index:02}", step,
                    group=index > 35, beginner=beginner)
