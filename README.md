# Gabagool Paper

Сервис бумажной торговли на коротких рынках Polymarket. Котировки берутся из публичных API, сделки исполняются на виртуальном балансе. Подписи ордеров и реальные средства не используются.

Логика цикла: обнаружение активного окна рынка, вход после резкого движения цены, хедж второй ноги по стоимости пары, учёт лимитов позиции и дневного убытка. Состояние и сигналы отображаются на веб-дашборде.

Стек: Python, FastAPI, httpx, Docker.

## Состав

- `app/gamma.py` — поиск текущего окна рынка
- `app/clob.py` — лучшие bid/ask и глубина стакана
- `app/engine.py` — цикл опроса, вход и хедж
- `app/paper.py` — виртуальный портфель
- `app/auth_middleware.py` — Basic Auth для дашборда и API
- `app/static/dashboard.html` — интерфейс мониторинга

Модель упрощённая: исполнение зависит от доступной глубины на лучшем уровне стакана. Если объёма недостаточно, сделка не открывается.

## Запуск

```bash
cp .env.example .env
docker compose build
docker compose up
```

Дашборд: http://localhost:8080

Нужен Docker Compose v2 (`docker compose`). Параметры стратегии задаются в `.env` и `docker-compose.yml`. Логин и пароль дашборда указываются в `.env` переменными `DASHBOARD_AUTH_USER` и `DASHBOARD_AUTH_PASSWORD`. Если они пустые, Basic Auth отключён.

Старый аккаунт: [github.com/EZharavin](https://github.com/EZharavin).
