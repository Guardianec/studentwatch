$ErrorActionPreference = 'Stop'
Push-Location (Join-Path $PSScriptRoot '../..')
try {
    $python = '.\.venv\Scripts\python.exe'
    if (!(Test-Path $python) -or !(Test-Path 'dist/index.html')) {
        throw 'Спершу підготуйте .venv та виконайте npm.cmd run build.'
    }
    if ($env:POSTUP_QA_PASSWORD) { Remove-Item Env:POSTUP_QA_PASSWORD }
    $env:PYTHON_DOTENV_DISABLED = '1'
    $env:POSTUP_MODE = 'development'
    $env:POSTUP_DATABASE_URL = ''
    $env:POSTUP_DB_NAME = ''
    $env:POSTUP_SERVE_WEB = '1'
    $directory = New-Item -ItemType Directory -Path '.qa/0.5.0' -Force
    $env:POSTUP_SQLITE_PATH = Join-Path $directory.FullName ('acceptance-' + [guid]::NewGuid() + '.sqlite3')
    & $python server/manage.py migrate --noinput
    if ($LASTEXITCODE -ne 0) { throw 'Помилка локальної міграції.' }
    & $python server/manage.py shell -c "exec(open('scripts/qa/ranking-seed.py', encoding='utf-8').read())"
    if ($LASTEXITCODE -ne 0) { throw 'Помилка створення штучних даних.' }
    Write-Host 'Сайт http://127.0.0.1:18505/ та адміністрування http://127.0.0.1:18505/admin/'
    Write-Host 'Пароль демо: Postup-Demo-050!'
    & $python -u server/manage.py runserver 127.0.0.1:18505 --insecure --noreload
} finally {
    Pop-Location
}
