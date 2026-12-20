# ДЗ6: наблюдаемость, SLO и устойчивость

Продолжение ДЗ5 в `backend/hw6`: Prometheus/Grafana, RED и бизнес-метрики,
таймауты и деградация зависимостей, открытая нагрузка k6. Выполнены оба бонуса:
bulkhead/load shedding и сквозной `trace_id` через всю фоновую цепочку.

## Подготовка

Нужны Python 3.12+, Docker Compose и запущенный Docker Engine. На этом Mac
используется Colima с 2 CPU / 4 GiB RAM. Предыдущие учебные Compose-проекты
на время измерений остановлены без удаления volumes.
Все команды ниже — из `backend/hw6`.

```bash
colima start --cpus 2 --memory 4 --disk 10 --mount none --ssh-config=false
brew install libpq
python3 -m venv .venv
source .venv/bin/activate
PATH="$(brew --prefix libpq)/bin:$PATH" \
LDFLAGS="-L$(brew --prefix openssl@3)/lib" \
CPPFLAGS="-I$(brew --prefix openssl@3)/include" \
python -m pip --isolated install --index-url https://pypi.org/simple/ -r requirements.txt
python -m pip check

docker compose up -d --wait --build
sh docker/redpanda/create_topics.sh
pgmigrate -d db -t latest migrate
python -m scripts.seed --count 1000
docker compose build k6
```

На Linux нужны системные пакеты разработки libpq/Python и компилятор вместо
Homebrew. Зависимости устанавливаются с официального PyPI. Корпоративное
зеркало не используется. Мигратор зависит от собираемого `psycopg2`.

Compose-проект `mldp-hw6` имеет свои volumes. PostgreSQL: `127.0.0.1:5438/hw6`,
учебные user/password `postgres`; Redis: `127.0.0.1:6380/0`; Kafka:
`127.0.0.1:9094`; Console: `http://127.0.0.1:8086`.
Prometheus: `http://127.0.0.1:9090`, Grafana: `http://127.0.0.1:3000`.
Prometheus/Grafana опубликованы только на localhost; Grafana использует
анонимный Admin по условию ДЗ и предназначена для локального стенда.

В профиле Colima нет монтирования папок хоста. Поэтому `observability-init`
копирует конфиги из Docker build context в named volumes, подключённые к
Prometheus/Grafana read-only. k6 получает сценарий и список ID при сборке.
Это сохраняет изоляцию VM; ручная настройка дашборда не нужна.
После изменения конфигов: `docker compose build observability-init`,
`docker compose run --rm observability-init`, затем
`docker compose restart prometheus grafana`.

## Запуск: команда на процесс

В трёх терминалах с активированным `.venv`:

```bash
MODEL_DELAY_MIN_S=.05 MODEL_DELAY_MAX_S=.3 \
python -m uvicorn main:app --host 0.0.0.0 --port 8000 \
  --no-access-log --log-config observability/logging.json > logs-api.jsonl 2>&1
```

```bash
MODEL_DELAY_MIN_S=.05 MODEL_DELAY_MAX_S=.3 \
python -m jobs.outbox_relay > logs-relay.jsonl 2>&1
```

```bash
MODEL_DELAY_MIN_S=.05 MODEL_DELAY_MAX_S=.3 \
python -m jobs.moderation_worker > logs-worker.jsonl 2>&1
```

API также запускается через `fastapi dev main.py --host 0.0.0.0`;
для структурированных startup-логов и повторяемых замеров выше показан uvicorn.
Порт 8000 перед запуском должен быть свободен. Worker отдаёт метрики на 8001,
relay — на 8002. Prometheus собирает три job через `host.docker.internal`
каждые 5 секунд. API слушает 0.0.0.0, чтобы контейнер мог до него достучаться.
Swagger: `http://127.0.0.1:8000/docs`.

## Настройки и поведение

| Переменная | По умолчанию | Назначение |
| --- | --- | --- |
| `MODEL_DELAY_MIN_S` | 0.1 | Минимальная задержка модели |
| `MODEL_DELAY_MAX_S` | 6 | Максимальная задержка модели |
| `MODEL_FAILURE_RATE` | 0 | Вероятность `ModelError` при реальной оценке |
| `MODEL_TIMEOUT_S` | 3 | Таймаут реального вызова модели |
| `MODEL_MAX_CONCURRENCY` | 32 | Максимум синхронных вызовов модели; 0 отключает bulkhead |
| `MODEL_QUEUE_TIMEOUT_S` | 0.05 | Максимальное ожидание места в bulkhead |
| `DB_POOL_MAX_SIZE` | 5 | Размер пула на процесс |
| `DB_ACQUIRE_TIMEOUT_S` | 0.2 | Максимальное ожидание соединения |
| `DATABASE_URL` | `postgresql://postgres:postgres@127.0.0.1:5438/hw6` | PostgreSQL |
| `REDIS_URL` | `redis://127.0.0.1:6380/0` | Redis |
| `REDIS_PREFIX` | `mldp:hw6` | Общий namespace API и worker |
| `KAFKA_BOOTSTRAP_SERVERS` | `127.0.0.1:9094` | Kafka |
| `WORKER_METRICS_PORT` | 8001 | Метрики worker |
| `RELAY_METRICS_PORT` | 8002 | Метрики relay |

Границы задержки из ДЗ5 сохранены. Новый таймаут 3 с из пункта 5 ограничивает
холодный запрос: при дефолтном диапазоне 0.1–6 часть оценок теперь даёт 503.
Для нагрузки используются предписанные 0.05–0.3 с; fault injection по умолчанию
выключен. Кэш/сохранённый результат обходят модель и её случайную ошибку.

`true` у `/predict` и `/simple_predict` означает разрешение публикации.
У `/moderation_result/{task_id}` `is_violation` имеет обратный смысл.
ID в JSON — положительный integer до 2147483647; неверный ввод даёт 400,
неизвестные item/task — 404, закрытое объявление — 409.

### Модель и пул БД

`asyncio.timeout` ограничивает модель; синхронный клиент получает 503 с
предложением `/async_predict`. В worker `ModelTimeoutError` и `ModelError`
превращаются в `TemporaryModerationError`: максимум три попытки, затем DLQ.
Bulkhead допускает не больше заданного числа синхронных оценок; переполнение
очереди возвращает 503 с `Retry-After: 1`. Worker в этот bulkhead не входит.

Модель выполняется **после освобождения соединения**: репозиторий получает
снимок данных и revision короткой транзакцией, ждёт модель, затем проверяет
revision и сохраняет результат новой короткой транзакцией. Закрытие во время
расчёта завершается сразу; поздний результат отклоняется. Изменённые данные
требуют повторного запроса (503), закрытые дают 409.

По закону Литтла число занятых соединений равно интенсивности запросов,
умноженной на время удержания. Если держать соединение во время 3-секундной
модели, пул из пяти соединений насытится уже примерно при 1.7 оценках/с;
короткие операции БД освобождают этот ресурс для остальных запросов.

### Redis и корректность после восстановления

Таймаут подключения и команды Redis — по 150 мс, автоматические ретраи
клиента отключены. Ошибки чтения/записи/удаления кэша логируются, увеличивают
`cache_requests_total{result="error"}` и допускают работу через PostgreSQL.
TTL результатов 300 с, pending — 2 с.

Чтобы Redis оставался необязательным и старый ответ не появился после
закрытия во время его сбоя, поколение кэша фиксируется в PostgreSQL вместе
с изменением. Кэш читается первым, но попадание дополнительно проверяет
**одну короткую запись версии в БД**, а не таблицу результатов или JOIN.
Это сознательный компромисс с полностью свободным от БД попаданием из ДЗ5:
версификация сохраняет корректность при отказе инвалидации и отражена
в нагрузочных замерах. Прямой SQL обходит репозиторные правила; меняйте данные
через `ItemsRepository.update/close` и `UsersRepository.set_verified`.

V004 добавляет `item_versions` и sequence поколений. V005 добавляет
`outbox.trace_id`. V001–V003 сохранены для установки с нуля.
У мигратора свой `db/migrations.yml`; `DATABASE_URL` его не меняет.

### Health checks

```bash
curl --noproxy '*' http://127.0.0.1:8000/health/live
curl --noproxy '*' http://127.0.0.1:8000/health/ready
```

Liveness всегда 200 и не обращается к зависимостям. Readiness проверяет
`SELECT 1` и Redis ping с таймаутами: без PostgreSQL — 503; без Redis — 200,
`status: degraded`, `dependencies.redis: unavailable`.
Health checks и `/metrics` исключены из `http_*`.

Проверка восстановления без перезапуска API:

```bash
docker compose stop redis
curl --noproxy '*' -X POST http://127.0.0.1:8000/simple_predict \
  -H 'Content-Type: application/json' -d '{"item_id":1}'
curl --noproxy '*' http://127.0.0.1:8000/health/ready
docker compose start redis
```

## Метрики и дашборд

`GET /metrics` отдаёт Prometheus exposition. HTTP path — шаблон маршрута:
`/moderation_result/{task_id}`, неизвестный маршрут — `unmatched`.
Ошибки обработчика учитываются как 500; in-flight уменьшается и при исключении.
Измерение заканчивается при доставке последней части ответа: фоновый аудит
не включается в пользовательскую HTTP-задержку.
Гистограмма содержит бакеты от 1 мс до 10 с, включая 500 мс SLI, 3 с timeout
и 6 с исходной модели. Перцентили Grafana вычисляет через `histogram_quantile`.

Бизнес-метрики: результат и длительность модели, hit/miss/error кэша,
`model_in_flight` и `model_rejected_total`. Worker считает completed/duplicate/failed,
повторы, подтверждённые DLQ sends и время создания задачи → коммит результата.
Relay обновляет размер/возраст outbox независимо от доступности Kafka.
Дополнительно видны заём соединений, очередь/таймауты пула, CPU процесса
и lag event loop. Лейблов с item/task/seller/trace ID нет.

Provisioning автоматически создаёт datasource `Prometheus` и дашборд
**Moderation — RED, dependencies and SLO**. JSON:
`observability/grafana/provisioning/dashboards/json/moderation.json`.
Панели показывают RED, модель/кэш, worker/outbox, SLI/error budget и насыщение.
Графики — скользящие минутные окна, k6 — точные квантили конкретного прогона;
приближение бакетов и разные окна объясняют различия чисел.

SLO и бюджеты подробно описаны в [SLO.md](SLO.md): доступность 99.5% и
99% ответов быстрее 500 мс за 30 дней. При плановых 50 запросах/с бюджеты —
648 000 ответов 5xx и 1 296 000 медленных ответов за 30 суток.

Алерт `SimplePredictErrorBudgetBurn` проверяет burn rate >14.4 на обоих окнах
1h/5m с `for: 30s`. Настоящее состояние firing при MODEL_FAILURE_RATE=0.2:

![Burn-rate alert firing](observability/screenshots/alert-firing.jpg)

Для этого эксперимента использованы 50 запросов/с в течение 180 с и холодный
профиль: синтетические сохранённые решения и отдельный Redis сбрасывались
раз в 5 секунд. Это заставляет вызывать модель, иначе кэш скрывает fault injection.
Для повторения запустите API с MODEL_FAILURE_RATE=.2, MODEL_MAX_CONCURRENCY=32
и задержкой .05–.3 с. Во втором терминале:

```bash
python -m scripts.reset_load
python -m scripts.run_load --name fault20pct --rate 50 --duration 180s
```

Параллельно в третьем терминале:

```bash
for fault_round in {1..35}; do
  sleep 5
  python -m scripts.reset_load
done
```

После проверки верните MODEL_FAILURE_RATE=0. Состояние и исходные результаты:
`load/results/alert-firing.json`,
`load/results/fault20pct.json`. Такие намеренные отказы также попадают в общий
SLI стенда; значение на дашборде не является оценкой реального месяца.

## Нагрузочное тестирование

```bash
# Сначала запуск трёх процессов с MODEL_DELAY_MIN_S=.05 MODEL_DELAY_MAX_S=.3.
python -m scripts.seed --count 1000
docker compose build k6
# Полностью холодный прогон: только выделенные учебные Redis и решения load_items.
python -m scripts.reset_load
python -m scripts.run_load --name cold50 --rate 50 --duration 30s
# Заполнить весь набор, затем измерить прогретый сервис.
python -m scripts.warm
python -m scripts.run_load --name warm50 --rate 50 --duration 30s
python -m scripts.run_load --name warm200 --rate 200 --duration 30s
python -m scripts.run_load --name warm600 --rate 600 --duration 30s
python -m scripts.run_load --name warm800 --rate 800 --duration 30s
```

Прямой запуск по условию:

```bash
docker compose run --rm k6 run -e RATE=50 -e DURATION=30s /scripts/k6.js
```

`constant-arrival-rate` сохраняет интенсивность входа при росте задержек.
ID выбирается случайно из `load/items.json`; VUs 100→500, обе границы можно
изменить через `VUS`/`MAX_VUS`. В labels/tags k6 используется постоянное имя
запроса, без ID. `scripts.run_load` сохраняет stdout, исходный summary и
PromQL с теми же формулами, что в дашборде; volume экспорта принадлежит uid k6.
Код 99 означает нарушенные thresholds и сохраняется как результат измерения.

`reset_load` удаляет только решения синтетического набора и делает FLUSHALL
**в выделенном Redis-контейнере этого Compose-проекта**. Таблицы/volumes других
ДЗ не трогаются. Не запускайте reset и нагрузку одновременно с pytest:
FLUSHALL затронет и тестовые namespaces в этом же учебном Redis.
Сброс сохранённых решений нужен, чтобы холодный прогон действительно вызывал
модель, а не только перечитывал уже вычисленное из PostgreSQL.

Измерено на macOS arm64 / Python 3.14.4, один API-процесс, пул 5,
MODEL_FAILURE_RATE=0, baseline MODEL_MAX_CONCURRENCY=0. VM Colima — 2 CPU / 4 GiB.
Это локальные короткие эксперименты, результаты зависят от окружения.

| Профиль / RATE | RPS k6 | p50, мс | p95, мс | p99, мс | 5xx/сеть | Cache hit (Prometheus) | Dropped |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| cold50 | 50.9 | 70.46 | 294.33 | 311.28 | 0.00% | 44.40% | 0 |
| warm50 | 51.0 | 5.02 | 11.78 | 38.66 | 0.00% | 100.00% | 0 |
| warm200 | 204.2 | 3.13 | 4.57 | 6.56 | 0.00% | 100.00% | 0 |
| warm400 | 408.2 | 2.49 | 4.22 | 9.54 | 0.00% | 99.34% | 0 |
| warm600 | 612.5 | 2.20 | 8.03 | 14.22 | 0.00% | 97.75% | 0 |
| warm800 | 782.9 | 2.24 | 536.29 | 717.28 | 13.65% | 99.35% | 924 |
| warm2000 | 1105.8 | 435.99 | 752.33 | 956.32 | 78.98% | 100.00% | 54889 |

Холодный и тёплый RATE=50 отличаются сбросом и полной предварительной
прогревкой 1000 ID. Остальные warm прогоны — по 30 секунд; warm2000 — 60 с.
Ошибки и квантили взяты из k6, cache hit ratio — PromQL за интервал прогона,
сохранённого вместе с результатом. Значения increase экстраполируются
Prometheus между scrape; это оценки, а не точные целочисленные счётчики.
Dropped iterations показываются отдельно: перегруженный генератор с maxVUs=500
не маскирует недоставленную часть заданного потока под успешную нагрузку.


Предел на проверенной сетке находится между RATE=600 (SLO пройден) и RATE=800
(SLO нарушен). Это интервал наблюдения, а не утверждение о точном максимуме.
На тяжёлом прогоне видны очередь и таймауты acquire при занятых пяти
соединениях, одновременно CPU API приближается к одному ядру. При этом
модель не удерживает соединение. Насыщается обслуживание коротких обращений
к БД на этом локальном стенде; bulkhead модели не устраняет перегрузку
прогретого пути проверки версий.

Самый тяжёлый профиль RATE=2000 / 60s; скриншоты сняты во время
повторного проверочного прогона `heavyproof2000` на финальных HTTP-метриках:

![RED during heavy load](observability/screenshots/heavy-red.jpg)

![DB queue and CPU saturation](observability/screenshots/heavy-saturation.jpg)

## Бонус 1: bulkhead/load shedding

Сравнение проводится при RATE=1000, DURATION=30s, на одном и том же холодном
наборе 1000 объявлений. Перед каждым прогоном выполнен `scripts.reset_load`.
Параметры задержки и пул одинаковые; меняется MODEL_MAX_CONCURRENCY (0 и 8),
MODEL_QUEUE_TIMEOUT_S=.05. Так проверяется защита именно модели, а не только
прогретого кэша.

```bash
# Перезапустить только API, сначала MODEL_MAX_CONCURRENCY=0, затем =8.
python -m scripts.reset_load
python -m scripts.run_load --name bulkhead0 --rate 1000 --duration 30s
# Повторить с API, запущенным с MODEL_MAX_CONCURRENCY=8:
python -m scripts.reset_load
python -m scripts.run_load --name bulkhead8 --rate 1000 --duration 30s
```

| MODEL_MAX_CONCURRENCY | p99 успешных, мс | Ошибки | Наблюдаемый пик модели | Три быстрых 200 после k6 |
| ---: | ---: | ---: | ---: | ---: |
| 0 | 902.50 | 69.40% | 48 | 0.262 с |
| 8 | 921.28 | 80.10% | 8 | 0.255 с |

Лимит действительно защитил модель: пик уменьшился с 48 до 8. При этом
p99 успешных ответов не улучшился, а доля отказов выросла: стенд одновременно
упирается в очередь пула БД/CPU, а bulkhead сознательно отбрасывает часть
холодных запросов. Это защита ресурса, не способ сделать перегруженную систему
успешной при любом RATE. После окончания обоих прогонов три быстрых 200
получены примерно за 0.26 с; задержки самих контрольных ответов — 5–7 мс.


Восстановление — три последовательных 200 быстрее 500 мс с интервалом 100 мс
сразу после выхода k6, до ожидания следующего scrape. Сам k6 к этому моменту
завершил свои in-flight итерации; это проверка поведения после остановки
генератора, а не отдельное измерение момента прекращения поступления запросов.
Индивидуальные наблюдения сохранены в `*-recovery.json`.

## Бонус 2: сквозной trace_id

`X-Request-ID` принимается (1–128 безопасных символов) или генерируется UUID.
Middleware кладёт ID в contextvars, возвращает в заголовке ответа и сбрасывает
контекст в finally. Логи JSON содержат trace_id; startup/фоновые строки без
конкретного запроса имеют `-`. Идентификаторы допустимы в логах, в метриках их нет.
Outbox сохраняет trace_id колонкой, relay передаёт Kafka header `trace_id`,
worker подхватывает его на время обработки и retry/DLQ.

```bash
curl --noproxy '*' -i -X POST http://127.0.0.1:8000/async_predict \
  -H 'Content-Type: application/json' -H 'X-Request-ID: hw6-my-request' \
  -d '{"item_id":1}'
grep 'hw6-my-request' logs-api.jsonl logs-relay.jsonl logs-worker.jsonl
```

Реальный проверенный вызов с `X-Request-ID: hw6-e2e-efc74f62b831446ea24835aae110e2cb` вернул 202, задача завершилась `completed`. Строки всех процессов:

```json
{"time": "2026-12-20T01:16:37.851868+00:00", "level": "INFO", "logger": "api", "trace_id": "hw6-e2e-efc74f62b831446ea24835aae110e2cb", "message": "moderation.task.created", "event_id": "61a4170f-d62e-4220-9a9d-ea411db126c9", "task_id": 1, "item_id": 1000}
{"time": "2026-12-20T01:16:38.423727+00:00", "level": "INFO", "logger": "__main__", "trace_id": "hw6-e2e-efc74f62b831446ea24835aae110e2cb", "message": "outbox.published", "event_id": "61a4170f-d62e-4220-9a9d-ea411db126c9", "item_id": 1000}
{"time": "2026-12-20T01:16:38.505297+00:00", "level": "INFO", "logger": "__main__", "trace_id": "hw6-e2e-efc74f62b831446ea24835aae110e2cb", "message": "moderation.completed", "event_id": "61a4170f-d62e-4220-9a9d-ea411db126c9", "task_id": 1, "item_id": 1000}
```

Полный сохранённый пример: `load/results/trace-example.json`.


## Тесты

```bash
pytest -m "not integration" -v
# При работающих PostgreSQL и Redis, без параллельной нагрузки/reset:
pytest -m integration -v
pytest -v
```

Из общей папки backend:

```bash
hw6/.venv/bin/python -m pytest -c hw6/pytest.ini hw6/tests -v
```

Фикстуры используют отдельную hw6_test на 5438, применяют миграции и очищают
её таблицы. Redis namespace уникален на тест, FLUSHDB не используется.
Kafka в pytest подменена моками; отдельный реальный прогон проверяет
API→Outbox→Kafka→worker. Модельный sleep подменён только в тестах,
кроме коротких тестов настоящего timeout.

Покрыты шаблоны path/unmatched/500/in-flight, health и исключение из метрик,
таймаут и 503, Redis error и продолжение ответа, ожидание пула, реальные TTL,
версии/инвалидация/закрытие/гонки, retry/DLQ и их счётчики, semaphore/Retry-After,
сквозные headers/context/outbox и отсутствие ID в labels.
Сохранены сценарии БД, relay, дедупликации, аудита и монитора из прежнего ДЗ.

**200 passed**: 58 юнитов и 142 интеграционных сценария, без пропусков. Реальная остановка
Redis сохранила 200 предсказания/закрытия и degraded readiness; остановка
PostgreSQL дала 503 readiness при живой liveness. После восстановления без
перезапуска API закрытый ID дал 409, предсказание другого ID — 200.
58 юнит-тестов отдельно прошли с остановленными обоими хранилищами.
Подробное свидетельство: `load/results/runtime-checks.json`.


## Остановка и откат

Остановите три Python-процесса через Ctrl+C и выполните `docker compose down`.
Без `-v` данные сохраняются. Предыдущие задания используют собственные папки,
БД и volumes и не требуют обратной миграции. Вернуться можно к `backend/hw5`.
`down -v` уничтожает только учебные volumes этого проекта, включая историю
Prometheus/Grafana и результаты k6; для обычной остановки он не нужен.

Проверка 20.12.2026: тестовые Python-процессы и контейнеры ДЗ6 остановлены,
volumes сохранены. Ранее работавшие контейнеры ДЗ4/ДЗ5 восстановлены.
