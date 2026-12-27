# Поступ

Академічний простір для учнів і вчителів. Учень через браузер подає досягнення, додає диплом, стежить за перевіркою та переглядає пояснення рейтингу. Учитель у програмі для Windows перевіряє подання, працює з групами, планує наступні кроки й готує звіти.

## Початок роботи у 1.0.0

1. **Учителю.** Встановіть [Поступ для Windows x64](https://github.com/Guardianec/studentwatch/releases/tag/v1.0.0), звірте контрольну суму. Потрібен WebView2. Відкрийте застосунок і звірте адресу сервера зі своєю установою перед входом.
2. **Учню.** Відкрийте запрошення в браузері, створіть обліковий запис і подайте заявку до групи. Після приєднання додайте перше досягнення та перевіряйте статус у портфоліо.
3. **Довідка.** Підказки першого входу можна перервати, вимкнути чи відкрити повторно в довідці.

[Плани, активності та локальні моделі](docs/guide-1.0.0.md) · [Інструкція оновлення сервера](docs/release-1.0.0.md)

## Локальний запуск

Для розробки потрібні Python 3.12+ і Node.js 22.12+. У PowerShell з кореня проєкту підготуйте сервер і створіть адміністратора:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r server/requirements.txt
.\.venv\Scripts\python.exe server/manage.py migrate
.\.venv\Scripts\python.exe server/manage.py createsuperuser
.\.venv\Scripts\python.exe server/manage.py runserver 127.0.0.1:8000 --insecure
```

Локально Django за замовчуванням використовує SQLite. Відкрийте http://127.0.0.1:8000/admin/ та додайте користувача з роллю «Учитель». У другому вікні PowerShell запустіть учнівський сайт:

```powershell
npm.cmd ci
npm.cmd run dev
```

Учнівський сайт відкривається на http://127.0.0.1:1420, а Vite проксіює `/api/` до Django. Для перевірки вчителя запустіть зібраний Windows-застосунок. `npm.cmd run tauri -- dev` також відкриває учительський клієнт. Для цього спочатку звільніть порт 1420 від окремого Vite. Параметри production наведено в [інструкції розгортання](docs/DEPLOYMENT.md).

## Збірка для Windows x64

Для збірки потрібні Rust із ціллю `x86_64-pc-windows-msvc`, Microsoft C++ Build Tools, Windows SDK та WebView2. Перелік компонентів є в [інструкції Tauri](https://v2.tauri.app/start/prerequisites/#windows).

```powershell
npm.cmd ci
npm.cmd run tauri -- build --target x86_64-pc-windows-msvc
```

Інсталятор NSIS з’явиться у `src-tauri/target/x86_64-pc-windows-msvc/release/bundle/nsis/`. Для запуску вже зібраної програми потрібен WebView2. Якщо його бракує, інсталятор налаштовано завантажити його з Microsoft. Інсталятор і виконувані файли збірки залишаються поза Git.

Без налаштування Windows-клієнт підключається до локального Django на порту 8000. Для онлайн-збірки задайте перевірену HTTPS-адресу в `POSTUP_API_ORIGIN` перед збіркою. Запрошення використовує поточну адресу сервера. Сайт учня має відкриватися за тією ж адресою.

## Перевірки та документація

```powershell
npm.cmd run build
.\.venv\Scripts\python.exe server/manage.py test postup
```

- [Вимоги й сценарії](docs/REQUIREMENTS.md)
- [Архітектура та схема даних](docs/ARCHITECTURE.md)
- [Правила дизайну і джерела](docs/DESIGN.md)
- [Дослідження звітів і першого запуску 0.6.0](docs/report-research-0.6.0.md)
- [Методика 0.5.0](docs/ranking-research-0.5.0.md) · [Дослідження дизайну 0.5.0](docs/design-research-0.5.0.md) · [Аудит 0.5.0](docs/ranking-audit-0.5.0.md)
- [Аудит 0.4.1](docs/ux-audit-0.4.1.md) · [Дослідження дизайну 0.4.1](docs/design-research-0.4.1.md) · [Результати перевірки 0.4.1](docs/usability-results-0.4.1.md)
- [Розгортання сервера й учнівського сайту](docs/DEPLOYMENT.md)
- [Налаштування та оновлення](docs/release-1.0.0.md)
- [Оновлення репозиторію на GitHub](docs/PUBLISH.md)
- [Дорожня карта](ROADMAP.md) · [Журнал змін](CHANGELOG.md)
