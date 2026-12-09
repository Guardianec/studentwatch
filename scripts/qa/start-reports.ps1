$ErrorActionPreference = 'Stop'
Push-Location (Join-Path $PSScriptRoot '../..')
try {
    $python = '.\.venv\Scripts\python.exe'
    if (!(Test-Path $python) -or !(Test-Path 'dist/index.html')) {
        throw 'Спершу підготуйте .venv та виконайте npm.cmd run build.'
    }
    $env:PYTHON_DOTENV_DISABLED = '1'
    $env:PYTHONUTF8 = '1'
    $env:POSTUP_MODE = 'development'
    $env:POSTUP_DATABASE_URL = ''
    $env:POSTUP_DB_NAME = ''
    $env:POSTUP_SERVE_WEB = '1'
    $env:POSTUP_QA_PASSWORD = 'Postup-Demo-060!'
    $qa = New-Item -ItemType Directory -Path '.qa/0.6.0' -Force
    $env:POSTUP_SQLITE_PATH = Join-Path $qa.FullName ('reports-' + [guid]::NewGuid() + '.sqlite3')
    & $python server/manage.py migrate --noinput
    if ($LASTEXITCODE -ne 0) { throw 'Локальна міграція не завершилася.' }
    & $python server/manage.py shell -c "exec(open('scripts/qa/reports-seed.py', encoding='utf-8').read())"
    if ($LASTEXITCODE -ne 0) { throw 'Не вдалося створити штучні дані.' }
    Write-Host 'Сайт та API 0.6.0 http://127.0.0.1:18506/'
    Write-Host 'У меню Пуск відкрийте Поступ 0.6 RC. Пароль демо Postup-Demo-060!'
    & $python -u server/manage.py runserver 127.0.0.1:18506 --insecure --noreload
} finally {
    Pop-Location
}
