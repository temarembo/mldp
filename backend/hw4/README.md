# ДЗ4: фоновая модерация через Outbox и Kafka

API сохраняет задачу и событие в одной транзакции PostgreSQL, отвечает `202`,
а предсказание выполняет отдельный воркер. Старые `/predict` и `/simple_predict`
сохранены. Реализация опирается на образец семинара:
https://github.com/dalegorov-study/auth/tree/lesson_5/jobs.

## Подготовка

Нужны Python 3.12+, Docker Compose и запущенный Docker Engine.
На этом Mac используется Colima, без Docker Desktop. Для двух БД и брокера
достаточно запустить VM с 4 GiB памяти:

```bash
colima start --cpus 2 --memory 4 --disk 10 --mount none --ssh-config=false
```

Все следующие команды выполняются из `backend/hw4`:

```bash
brew install libpq
python3 -m venv .venv
source .venv/bin/activate
PATH="$(brew --prefix libpq)/bin:$PATH" \
LDFLAGS="-L$(brew --prefix openssl@3)/lib" \
CPPFLAGS="-I$(brew --prefix openssl@3)/include" \
python -m pip --isolated install --index-url https://pypi.org/simple/ -r requirements.txt
python -m pip check

docker compose up -d --wait
sh docker/redpanda/create_topics.sh
pgmigrate -d db -t latest migrate
mkdir -p logs
```

Для Linux вместо Homebrew нужны системные пакеты разработки libpq/Python
и компилятор: мигратор зависит от `psycopg2`, собираемого из исходников.
`psycopg2-binary` также указан согласно условию. Зависимости устанавливаются
из официального PyPI, корпоративное зеркало не используется.

Топики и миграции можно создавать повторно. Создаются `moderation.requests`
с 3 партициями и `moderation.requests.dlq` с 1 партицией. Скрипт пропускает
существующие топики, но не скрывает ошибку создания отсутствующего топика.

Это отдельный Compose-проект `mldp-hw4`: PostgreSQL слушает **127.0.0.1:5436**,
БД `hw4`, учебные пользователь/пароль `postgres`. Порт отличается от ДЗ3,
чтобы оба задания могли работать одновременно. Все опубликованные порты
привязаны только к localhost. Брокер — `127.0.0.1:9092`,
Redpanda Console — http://127.0.0.1:8080. Docker volumes хранят данные БД и Kafka.

## Запуск: по одному процессу в отдельных терминалах

В каждом терминале перейдите в `backend/hw4` и активируйте `.venv`.

```bash
fastapi dev main.py --host 127.0.0.1
```

```bash
python -m jobs.outbox_relay
```

```bash
python -m jobs.moderation_worker
```

Swagger: http://127.0.0.1:8000/docs.

Параметры окружения:

| Переменная | Значение по умолчанию |
| --- | --- |
| `DATABASE_URL` | `postgresql://postgres:postgres@127.0.0.1:5436/hw4` |
| `KAFKA_BOOTSTRAP_SERVERS` | `127.0.0.1:9092` |
| `AUDIT_LOG_PATH` | `logs/predictions.jsonl` относительно папки ДЗ4 |
| `MONITOR_LOG_PATH` | `logs/moderation_monitor.log` относительно папки ДЗ4 |

У мигратора отдельная конфигурация `db/migrations.yml`; `DATABASE_URL` её
не изменяет. При смене БД настройте и приложение, и мигратор.

## Пример API

```bash
python seed_demo.py
```

Скрипт добавляет три объявления и печатает ID и ожидаемый результат прежнего
`predict`. Используйте фактический ID вместо `1`:

```bash
curl --noproxy '*' -i -X POST http://127.0.0.1:8000/async_predict \
  -H 'Content-Type: application/json' -d '{"item_id": 1}'
```

Ответ `202 Accepted`:

```json
{"task_id": 1, "status": "pending"}
```

Подставьте возвращённый `task_id`:

```bash
curl --noproxy '*' http://127.0.0.1:8000/moderation_result/1
```

Пока задача в очереди:

```json
{"task_id": 1, "status": "pending", "is_violation": null, "error_message": null}
```

Для разрешённого объявления после обработки:

```json
{"task_id": 1, "status": "completed", "is_violation": false, "error_message": null}
```

`is_violation` означает **наличие нарушения** и равен обратному значению
прежнего булева ответа: `not (is_verified_seller or images_qty > 0)`.
У старых ручек `true` по-прежнему означает разрешение публикации.
При `failed` результат `null`, поле `error_message` содержит причину.

ID обязательны, положительны и не превышают 2147483647. В JSON тип строго
целочисленный: `"1"`, `true`, `1.0`, `null` и лишние поля дают 400.
Путь `task_id` принимает десятичную запись целого ID. Неверный ID — 400,
отсутствующее объявление/задача — 404, неожиданный сбой API — 500.

## Транзакции и гарантии доставки

- `/async_predict` проверяет объявление и создаёт `moderation_results` вместе
  с `outbox` в одной транзакции. При сбое вставки события задача тоже откатывается.
  API не подключается к Kafka и не вызывает предсказание.
- Relay выбирает неопубликованные события через `FOR UPDATE SKIP LOCKED`.
  После подтверждённого `send_and_wait` устанавливает `published_at` в той же
  транзакции. Несколько relay могут работать одновременно. При сбоях БД/Kafka
  процесс логирует ошибку и повторяет попытку; отправка ограничена таймаутом.
- Kafka key — строковый `item_id`, поэтому сообщения одного объявления
  направляются в одну партицию. Воркер использует группу `moderation-worker`
  и `enable_auto_commit=False`.
- В одной транзакции воркер вставляет `event_id` в `processed_events` с
  `ON CONFLICT DO NOTHING RETURNING event_id`, вычисляет предсказание и сохраняет
  результат. Уже зафиксированное событие повторно не вызывает предсказание.
  При откате транзакции обработку можно выполнить заново.
- `TemporaryModerationError` повторяется до 3 попыток, включая первую.
  `PermanentModerationError` сразу отправляется в DLQ. Backoff:
  `min(0.5 * 2**attempt, 8) + uniform(0, 0.2)`, `attempt` начинается с нуля.
  Потолок экспоненциальной части — 8 секунд, с jitter максимум 8.2 секунды.
- При окончательной ошибке воркер сначала подтверждает запись в DLQ,
  затем сохраняет `failed` и отметку события в БД, после этого коммитит
  конкретный offset + 1. Если DLQ или запись БД недоступны, offset остаётся
  незафиксированным: воркер повторяет то же сообщение, не продвигаясь к следующему.
- DLQ содержит `original`, `error_type`, `error`, `attempts`, `failed_at`,
  `source` с topic/partition/offset. Ключ сохраняется. Повреждённые байты
  сохраняются в `original.raw_base64`.

Это at-least-once: сбой между Kafka send и коммитом БД может дать повторную
доставку; после DLQ send и до сохранения `failed` возможен дубль в DLQ.
Единой транзакции PostgreSQL+Kafka здесь нет. Идемпотентность защищает
зафиксированный результат предсказания, но не обещает ровно одну доставку.

Таблицы `users` и `items` продолжают схему ДЗ3. Миграция V002 добавляет
`moderation_results`, `outbox` и `processed_events`. Исторический `item_id`
задачи намеренно хранится без внешнего ключа на `items`: физическое удаление объявления
должно сохранить задачу, чтобы воркер перевёл её в `failed`, а клиент получил причину.

## Аудит и BackgroundTasks

После успешных `/predict` и `/simple_predict` через `BackgroundTasks` дописывается
строка JSON в `logs/predictions.jsonl`: `time`, `item_id`, `result`, `endpoint`.
Запись синхронной файловой функции выполняется в thread pool; ошибка записи
логируется и не меняет ответ клиенту.

Если сервис перезапустится сразу после ответа, аудит-запись может потеряться:
BackgroundTasks хранит работу только в памяти процесса. Для задач модерации
использован сохраняемый в БД Outbox, чтобы после перезапуска продолжить доставку.

## Монитор и cron

Разовая проверка:

```bash
python -m jobs.moderation_monitor
cat logs/moderation_monitor.log
```

Одна JSON-строка содержит `ok`, `time`, `pending_count`,
`pending_oldest_age_seconds`, `outbox_unpublished_count`,
`outbox_oldest_age_seconds`, `failed_last_hour`, `alert`.
Для пустой очереди возраст равен нулю. `alert=true`, если старейшая pending-задача
старше 600 секунд. Метрики возраста неотрицательны, failed считаются за последний час.
При недоступной БД записываются `ok=false`, время и текст ошибки без traceback,
процесс завершается с кодом 1. `fcntl.flock(LOCK_EX | LOCK_NB)` не позволяет
двум экземплярам с одним путём лога работать одновременно; второй сразу выходит.

`jobs/crontab.example` содержит строку запуска раз в 5 минут с полными путями
и перенаправлением stdout/stderr. На другой машине замените все абсолютные пути,
создайте `logs/`, затем добавьте строку через `crontab -e`.
Установка cron автоматически не выполняется.

## Проверка

При работающем PostgreSQL, из `backend/hw4`:

```bash
pytest -v
python -m pytest -v
```

Kafka для pytest не нужна: producer/consumer подменяются моками, backoff sleep
подменяется, чтобы тесты не ждали. Интеграционные тесты используют настоящую
PostgreSQL на 127.0.0.1:5436 и отдельную БД **hw4_test**. Фикстуры создают её,
применяют обе миграции, очищают тестовые таблицы до/после сценария и закрывают
соединения. В hw4_test нельзя хранить ценные данные. Одновременные независимые
pytest-процессы против одной тестовой БД не поддерживаются.

Покрытие включает прежние ручки, создание задачи/события, все статусы,
валидацию, откат при отказе Outbox, relay и SKIP LOCKED, последовательные
и конкурентные дубли, retry, DLQ, отказ DLQ и потерю подтверждения offset,
backoff, аудит при успехе/ошибке записи, метрики, недоступную БД и реальную
межпроцессную блокировку монитора.

Из общей папки `backend`:

```bash
hw4/.venv/bin/python -m pytest -c hw4/pytest.ini hw4/tests -v
```

Простой pytest из backend по-прежнему выбирает ДЗ1.

## Проверенный результат

12.12.2026, macOS arm64 / Python 3.14.4: 136 тестовых сценариев проходят,
в том числе из общей папки backend. `pip check` не обнаружил конфликтов,
миграции и создание топиков повторно выполняются без ошибок.

Отдельно проверена реальная цепочка API → PostgreSQL → relay → Redpanda → worker:
API принимал задачи при выключенном брокере, после его включения задачи
завершились; дубль был пропущен, удалённое объявление получило failed и попало
в настоящий DLQ. Проверены аудит и CLI-монитор при доступной/недоступной БД.
Проверочные Python-процессы остановлены; установка cron не выполнялась.

## Остановка и откат

Остановите Python-процессы через Ctrl+C и выполните:

```bash
docker compose down
```

Volumes сохраняются. `docker compose down -v` уничтожает учебные данные БД
и Kafka. Изменения находятся только в папке ДЗ4 и ссылке из общего README;
предыдущие ДЗ и их базы не требуют миграции. Cron, если установлен вручную,
удаляется отдельно из `crontab -e`.
