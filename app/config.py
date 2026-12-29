from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    host: str = "0.0.0.0"
    port: int = 8080

    gamma_base: str = "https://gamma-api.polymarket.com"
    clob_base: str = "https://clob.polymarket.com"

    # Polymarket recurring BTC Up/Down (15m windows — как в вашем описании)
    series_slug: str = "btc-up-or-down-15m"

    starting_balance_usd: float = 10_000.0
    poll_interval_sec: float = 2.0

    # Dump-and-hedge (упрощённая модель из вашего ТЗ)
    dump_drop_threshold: float = 0.15  # падение best ask за окно, доля (15%)
    dump_lookback_sec: float = 12.0
    probe_window_sec: float = 180.0  # «первые 1–3 минуты» — гибкий горизонт поиска дампа
    target_pair_cost: float = 0.97  # используется только если fee_aware_hedge_gate=False
    leg1_notional_usd: float = 50.0
    # Хедж: полная стоимость двух ног с комиссией taker на каждую — должна быть ≤ 1 − buffer (на шер пары).
    fee_aware_hedge_gate: bool = True
    pair_profit_buffer: float = 0.002  # минимальный запас после комиссий (доля от $1 на шер пары)
    # Требовать на лучшем ask не меньше leg1_shares (hedge) / planned leg1 (entry).
    require_leg1_ask_depth: bool = True
    require_hedge_ask_depth: bool = True
    hedge_timeout_sec: float = 300.0
    # Если True — по истечении hedge_timeout_sec leg1 продаётся по bid (paper stop). False — ждём хедж до смены окна.
    hedge_timeout_stop_enabled: bool = False
    # При смене 15m окна: paper-продажа leg1 по последнему bid (если фаза leg1_open).
    window_unhedged_exit_enabled: bool = True
    settlement_buffer_sec: float = 45.0

    taker_fee_rate: float = 0.07  # из типичного feeSchedule crypto_fees_v2 на этих рынках

    max_position_usd: float = 500.0
    max_daily_loss_usd: float = 400.0

    log_buffer: int = 200
    # Не дублировать одинаковые depth-сигналы чаще, чем раз в N с (иначе засорение при poll 2с).
    signal_depth_throttle_sec: float = 20.0

    # Если оба заданы — дашборд и /api/* закрыты HTTP Basic; /health без пароля (healthcheck).
    dashboard_auth_user: str | None = None
    dashboard_auth_password: str | None = None


settings = Settings()
