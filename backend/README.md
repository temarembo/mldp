# Backend

**[Итоговый проект · Модерация объявлений](final/README.md)** | [Скринкаст](final/demo/moderation.mp4) | [SLO](final/SLO.md)

Домашние задания курса Backend в общем репозитории магистратуры.
Каждое задание находится в собственной папке `hwN`.

- [ДЗ1: API модерации объявлений](hw1/README.md).
- [ДЗ2: asyncio и threading](hw2/README.md).
- [ДЗ3: PostgreSQL и предсказание по ID](hw3/README.md).
- [ДЗ4: фоновая модерация, Outbox и Kafka](hw4/README.md).
- [ДЗ5: Redis-кэш и закрытие объявлений](hw5/README.md).
- [ДЗ6: наблюдаемость, SLO и устойчивость](hw6/README.md).

## Окружение первого ДЗ

Из папки `backend`:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r hw1/requirements.txt
```

## Тесты первого ДЗ

Из папки `backend` с активированным окружением:

```bash
pytest -v
```

Эквивалентный запуск — `python -m pytest -v`. Обе команды также работают из
папки `hw1`. Конфигурация `pytest.ini` добавляет `hw1` в путь импортов и
ограничивает поиск тестов первым ДЗ при запуске из папки курса.

## Запуск первого ДЗ

```bash
cd hw1
fastapi dev
```

Эквивалентная команда запуска — `python -m fastapi dev`.

Контракт API, примеры запросов и ограничения описаны в [README первого ДЗ](hw1/README.md).
