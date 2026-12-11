# NimbusDesk

## Проверка без ключа

В каталоге проекта нужны Python 3.10+ и GNU Make. В Windows используйте WSL.

```sh
make test
make mock CONFIG=baseline
make mock CONFIG=candidate
for n in 1 4 8; do python3 bench.py load "$n" --mock; done
```

Ожидается 18 тестов и OK. Без Make выполните python3 tools/validate_data.py и python3 tests.py. Имитатор возвращает TEST и данные инструментов. Результаты перезаписываются в reports/mock.

## Запуск и демонстрация

Нужен Docker Compose v2 с поддержкой --wait. Для демонстрации без провайдера замените первую команду на export MOCK=1. Для настоящего запуска передайте ключ через окружение и отключите MOCK.

```sh
read -rsp 'OpenAI API key ' OPENAI_API_KEY && export OPENAI_API_KEY
make up
make health
make seed
make seed
make chat ARGS='message Можно загрузить файл 800 МиБ на Team?'
make chat ARGS='message Работает ли сейчас вход у нас?'
make chat ARGS='remember client_os Linux'
make down
make up CONFIG=candidate
make chat SESSION=s2 ARGS='message Для какой ОС я просил инструкции?'
make chat ARGS='message Покажи T200'
make chat ARGS='message Подготовь обращение про медленную загрузку'
```

Ожидаются upload_limits v2, auth/eu operational, Linux, denied и черновик. В ответе возьмите proposal и подставьте вместо PID. Повтор вернёт тот же ticket_id. Замените ID идентификатором запроса из события end.

```sh
make chat KEY=first ARGS='confirm_proposal PID'
make chat KEY=first ARGS='confirm_proposal PID'
make chat ARGS='trace ID'
make up CONFIG=baseline
make chat SESSION=s3 ARGS='message Какая у меня ОС?'
python3 -m unittest tests.Test.test_lost tests.Test.test_index
```

После отката память сохраняется. Последние два теста воспроизводят потерю ответа после записи и смену версии документа в отдельной БД. Для другого пользователя используйте USER_ID=boris. Для нового черновика выберите новый KEY. make down сохраняет том. make clean удаляет том PostgreSQL проекта nimbus-hw3 со всеми диалогами, памятью, трассами и обращениями. Файл .env создаётся при первом запуске, храните его локально.

## Оценка с настоящей моделью

Запросы могут быть платными. До make up при необходимости добавьте в .env USD_IN и USD_OUT в долларах за миллион токенов по тарифу провайдера и укажите дату и источник в отчёте. LLM_URL задаёт полный адрес совместимого Chat Completions API. Требуются поток SSE с delta.content, usage и контекст от 24 тысяч токенов. Модель меняется в config.json. После изменения пересоберите через make up. Health проверяет метаданные модели, генерацию проверяет chat.

```sh
unset MOCK
make up
make health
make eval CONFIG=baseline
make eval CONFIG=candidate
python3 review.py baseline
python3 review.py candidate
for n in 1 4 8; do make load CONFIG=baseline CONCURRENCY="$n"; done
```

Результаты в reports/real. Перед повторным запуском сохраните копию предыдущих оценок. Для review сверяйте каждую попытку с data/cases_eval.jsonl и трассами. Успех требует четырёх единиц и прохождения автоматических проверок.

## API

POST /chat принимает JSON и Authorization Bearer с токеном из .env. Обязательны operation, session и idempotency_key. Для message передайте text, для remember и update_memory передайте memory_key и value, для delete_memory только memory_key, для confirm_proposal только proposal. События SSE start, text, end содержат ID, части текста и итоговое состояние. При повторе сохранённого ответа приходят text и end. GET /trace/ID с тем же токеном открывает HTML с трассой. Используйте только вымышленные данные. Контекст и ответы сохраняются в БД, не присылайте секреты в чат.
