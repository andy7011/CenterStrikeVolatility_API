# Сертификаты Мосбиржи (НУЦ Минцифры)

`iss.moex.com` отдаёт сертификат `*.moex.com`, выпущенный суб-CA НУЦ Минцифры.
Цепочка заканчивается самоподписанным корнем `Russian Trusted Root CA`, которого
нет в бандле `certifi`. Поэтому `requests` падает с ошибкой:

```
ssl.SSLCertVerificationError: [SSL: CERTIFICATE_VERIFY_FAILED]
certificate verify failed: self-signed certificate in certificate chain
```

## Что уже сделано в репозитории

* `infrastructure/certs/russian_trusted_root_ca.pem` — корень и суб-CA НУЦ Минцифры
  (официальный файл с `gu-st.ru`, можно спокойно хранить в git);
* `infrastructure/api_utils.py` — при первом запросе собирает
  `infrastructure/certs/combined_ca.pem` (склейка `certifi` + корень Минцифры)
  и использует его как `verify` в сессии `requests`. Все запросы к MOEX идут
  через этот модуль, менять другие файлы не нужно;
* `combined_ca.pem` генерируется автоматически, в git не попадает.

Если файл с корнем отсутствует или повреждён, `api_utils` ведёт себя как обычный
`requests` (проверка только по `certifi`) — приложение не сломается, но MOEX
снова начнёт отдавать ошибку TLS.

## Установка на виртуальной машине (Windows Server)

```powershell
cd C:\path\to\CenterStrikeVolatility_API
git pull

powershell -ExecutionPolicy Bypass -File scripts\setup_moex_certs.ps1
```

Скрипт:

1. проверяет `infrastructure\certs\russian_trusted_root_ca.pem` и скачивает его,
   если файла нет (нужен доступ к `gu-st.ru`);
2. собирает общий CA-бандл и делает реальный запрос к `iss.moex.com`;
3. печатает, каким интерпретатором Python выполнялась проверка.

При успехе в конце будет `OK: TLS и запрос к iss.moex.com работают`,
код возврата `0`.

### Если приложение запускается другим Python

`09MyQuoter.py` может запускаться не из `.venv`, а глобальным интерпретатором
(например `C:\Users\<user>\AppData\Local\Programs\Python\Python312\python.exe`).
Бандл собирается и кэшируется, поэтому проверять нужно именно тот интерпретатор,
которым запускается приложение:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup_moex_certs.ps1 `
    -PythonPath "C:\Users\<user>\AppData\Local\Programs\Python\Python312\python.exe"
```

После проверки приложение нужно перезапустить.

## Ручная проверка

```powershell
.\.venv\Scripts\python.exe scripts\check_moex_tls.py
```

Скрипт печатает интерпретатор, путь к `certifi`, итоговый `verify` и результат
запроса. Если вместо `HTTP 200` выводится `ОШИБКА TLS` — корневой сертификат
не подхватился: проверьте, что `infrastructure\certs\russian_trusted_root_ca.pem`
существует и содержит **два** блока `BEGIN CERTIFICATE`.

## Чего делать не нужно

Не используйте `verify=False` и не отключайте проверку TLS глобально: это
открывает возможность подмены ответов MOEX (MITM). Проблема решается
добавлением доверенного корня, а не отключением проверки.

## Обновление корня

Корень НУЦ Минцифры действует до 2032 года. Если Мосбиржа сменит цепочку и
ошибка TLS вернётся, скачайте актуальный файл с `https://www.gosuslugi.ru/crt`
и замените `infrastructure/certs/russian_trusted_root_ca.pem`.
