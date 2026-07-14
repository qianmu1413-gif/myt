import os
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_DIR = BACKEND_DIR.parent
DEFAULT_SQLITE_PATH = (BACKEND_DIR / "moyunteng.db").resolve()
DEFAULT_TEMPLATE_BACKUP_PATH = (PROJECT_DIR / "tmp-backups" / "xhsBEIFEN1.5-2026040716-Cb09a3.tar.gz").resolve()
DEFAULT_XHS_CREATE_IMAGE_NAME = os.environ.get("MYT_DEFAULT_IMAGE_NAME", "registry.cn-guangzhou.aliyuncs.com/mytos/dobox:Q14_v3_all_202603191707")
DEFAULT_XHS_CREATE_DNS = os.environ.get("MYT_HOST_DEFAULT_DNS", "223.5.5.5")
DEFAULT_XHS_INSTALL_APK_PATH = (PROJECT_DIR / "tmp" / "apk_inspect" / "xhs_base.apk").resolve()


def _normalize_database_url(database_url: str) -> str:
    value = str(database_url or "").strip()
    sqlite_prefix = "sqlite+aiosqlite:///"
    if not value.startswith(sqlite_prefix):
        return value

    sqlite_path = value[len(sqlite_prefix):]
    if sqlite_path.startswith("/"):
        return value

    return f"{sqlite_prefix}{(BACKEND_DIR / sqlite_path).resolve()}"


def _default_project_file(path: Path) -> str:
    return str(path) if path.exists() else ""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BACKEND_DIR / ".env"),
        case_sensitive=True,
    )

    # Application
    APP_NAME: str = "云阵"
    APP_VERSION: str = "1.0.0"
    DEBUG: bool = True
    SQL_ECHO: bool = False

    # Server
    HOST: str = "0.0.0.0"
    PORT: int = 8000
    CONSOLE_API_TOKEN: str = ""
    CONSOLE_API_TOKEN_HEADER: str = "X-Console-Token"
    CONSOLE_API_TOKEN_QUERY: str = "access_token"

    # Database
    DATABASE_URL: str = f"sqlite+aiosqlite:///{DEFAULT_SQLITE_PATH}"

    # Redis
    REDIS_URL: str = "redis://redis:6379/0"

    # Celery
    CELERY_BROKER_URL: str = "amqp://guest:guest@rabbitmq:5672//"
    CELERY_RESULT_BACKEND: str = "redis://redis:6379/1"

    # JWT
    SECRET_KEY: str = "your-secret-key-change-in-production"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24  # 24 hours

    # CORS
    CORS_ORIGINS: list = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:8080",
        "http://127.0.0.1:8080",
        "http://203.10.98.186",
        "http://203.10.98.186:80",
    ]

    # Moyunteng API
    MOYUNTENG_API_URL: str = "https://api.moyunteng.com"
    MOYUNTENG_API_KEY: str = ""
    MOYUNTENG_API_VERSION: str = "v2"  # v2 或 v3

    # SMS Platform
    GRIZZLYSMS_API_KEY: str = ""
    FIVESIM_API_KEY: str = ""
    XHS_SMS_PROVIDER: str = "grizzly_sms"
    XHS_SMS_PROVIDER_FALLBACKS: str = ""
    XHS_SMS_WAIT_RETRIES: int = 2
    XHS_SMS_WAIT_TIMEOUT_SECONDS: int = 60
    XHS_MAX_USED_PHONES: int = 4
    XHS_MAX_ACQUIRED_PHONES: int = 4
    GRIZZLYSMS_COUNTRY: str = "netherlands"
    GRIZZLYSMS_COUNTRY_CANDIDATES: str = ""
    GRIZZLYSMS_MAX_PRICE: str = "0.013"
    FIVESIM_COUNTRY: str = "england"
    FIVESIM_COUNTRY_CANDIDATES: str = "england"
    FIVESIM_MAX_PRICE: str = "0.06"
    XHS_CAPTCHA_SOLVER: str = "jshook"
    XHS_JSHOOK_COMMAND: str = ""
    XHS_JSHOOK_URL: str = ""
    XHS_CAPTCHA_AI_URL: str = "http://127.0.0.1:18081/solve"
    XHS_CAPTCHA_AI_API_KEY: str = ""
    XHS_CAPTCHA_AI_TIMEOUT_SECONDS: float = 30.0
    XHS_CAPTCHA_AI_PREFER: bool = True
    XHS_CAPTCHA_UPSTREAM_BASE_URL: str = ""
    XHS_CAPTCHA_UPSTREAM_API_KEY: str = ""
    XHS_CAPTCHA_AI_OPENAI_MODEL: str = "gpt-5.4-mini"
    XHS_CAPTCHA_AI_OPENAI_MODEL_CANDIDATES: str = "gpt-5.4-mini,gpt-5.4"
    XHS_CAPTCHA_AI_OPENAI_ATTEMPTS: int = 2

    # KuaiDaiLi DPS / order API
    KDL_ORDER_ID: str = ""
    KDL_ORDER_SECRET_ID: str = ""
    KDL_ORDER_SECRET_KEY: str = ""
    KDL_ACCOUNT_SECRET_ID: str = ""
    KDL_ACCOUNT_SECRET_KEY: str = ""
    KDL_PLAINTEXT_SIGNATURE: bool = False
    KDL_TIMEOUT_SECONDS: int = 15

    # CanghaiIP upstream API
    CANGHAIIP_API_BASE_URL: str = "http://api.canghaiip.com"
    CANGHAIIP_API_TOKEN: str = ""
    CANGHAIIP_USERNAME: str = ""
    CANGHAIIP_PASSWORD: str = ""
    CANGHAIIP_TIMEOUT_SECONDS: float = 30.0
    CANGHAIIP_DEFAULT_CID: int = 30
    CANGHAIIP_DEFAULT_ISRAND: str = "3"
    CANGHAIIP_DEFAULT_PORT: int = 0

    # BenFuIP upstream API
    BENFUIP_API_BASE_URL: str = "https://api.benfuip.com"
    BENFUIP_USERID: str = ""
    BENFUIP_API_KEY: str = ""
    BENFUIP_TIMEOUT_SECONDS: float = 30.0
    BENFUIP_PROXY_TYPE: str = "socks5"

    # MYT V3 主机 SDK API（盒子内 SDK API）
    MYT_HOST_API_URL: str = "http://192.168.2.125:8000"
    MYT_HOST_IP: str = "192.168.2.125"
    MYT_PUBLIC_HOST_API_URL: str = ""
    MYT_PUBLIC_HOST_IP: str = ""
    MYT_LAN_HOST_API_URL: str = ""
    MYT_LAN_HOST_IP: str = ""
    MYT_HOST_API_TIMEOUT: int = 20
    MYT_ENDPOINT_PREFER_LAN: bool = True
    MYT_ENDPOINT_PROBE_TIMEOUT_SECONDS: float = 0.35
    MYT_ENDPOINT_CACHE_TTL_SECONDS: int = 15
    MYT_V3_TEMPLATE_CLOUD_NAME: str = "test_copy_1"
    MYT_XHS_TEMPLATE_CLOUD_NAME: str = "xhsBEIFEN1.5"
    MYT_XHS_TEMPLATE_BACKUP_FILE: str = _default_project_file(DEFAULT_TEMPLATE_BACKUP_PATH)
    MYT_XHS_TEMPLATE_BACKUP_SERVER_NAME: str = ""
    MYT_XHS_FRESH_CLOUD_MODE: str = "import"
    MYT_XHS_CREATE_IMAGE_NAME: str = DEFAULT_XHS_CREATE_IMAGE_NAME
    MYT_XHS_CREATE_DNS: str = DEFAULT_XHS_CREATE_DNS
    MYT_XHS_INSTALL_APK_PATH: str = _default_project_file(DEFAULT_XHS_INSTALL_APK_PATH)
    # V3 默认走主机 API `POST /android/import`。
    # 仅在明确需要兼容旧版 V2 Super SDK 本地导入时，才显式开启该开关。
    MYT_PREFER_LOCAL_IMPORT: bool = False
    MYT_XHS_TARGET_MODEL: str = "SM-S721B_v9"
    MYT_V3_DOBOX_FPS: str = "24"
    MYT_V3_DOBOX_WIDTH: str = "1080"
    MYT_V3_DOBOX_HEIGHT: str = "2340"
    MYT_V3_DOBOX_DPI: str = "450"
    MYT_ADB_SERVER_PORT: int = 5038
    MYT_BACKUP_OUTPUT_ROOT: str = "./run-logs/cloud-backups"

    # Self-built redroid direct preview/control. This is intentionally separate
    # from Moyunteng slot APIs because redroid currently has no working MYT API.
    MYT_REDROID_DIRECT_ENABLED: bool = True
    MYT_REDROID_HOST_IP: str = "192.168.2.125"
    MYT_REDROID_SSH_PORT: int = 22
    MYT_REDROID_SSH_USER: str = "user"
    MYT_REDROID_SSH_PASSWORD: str = ""
    MYT_REDROID_SUDO_PASSWORD: str = ""
    MYT_REDROID_CONTAINER_NAMES: str = "codex-redroid14-test-direct"
    MYT_REDROID_DEVICE_LABEL: str = "自建 redroid 云机"
    MYT_REDROID_SSH_CONNECT_TIMEOUT_SECONDS: float = 5.0
    MYT_REDROID_COMMAND_TIMEOUT_SECONDS: float = 8.0

    # 坑位 / 运行云机拓扑同步
    SLOT_RUNTIME_SYNC_ENABLED: bool = True
    SLOT_RUNTIME_SYNC_INTERVAL_SECONDS: int = 30
    SLOT_RUNTIME_SYNC_STARTUP_DELAY_SECONDS: int = 3

    # 批量注册中断/悬挂任务巡检
    BATCH_REGISTER_STALE_RECONCILE_ENABLED: bool = True
    BATCH_REGISTER_STALE_RECONCILE_INTERVAL_SECONDS: int = 60
    BATCH_REGISTER_STALE_RECONCILE_STARTUP_DELAY_SECONDS: int = 20

    # 小红书私信后台同步
    XHS_MESSAGE_AUTO_SYNC_ENABLED: bool = True
    XHS_MESSAGE_AUTO_SYNC_INTERVAL_SECONDS: int = 120
    XHS_MESSAGE_REALTIME_ENABLED: bool = True
    XHS_MESSAGE_REALTIME_INTERVAL_SECONDS: int = 2
    XHS_MESSAGE_REALTIME_STARTUP_DELAY_SECONDS: int = 2
    XHS_MESSAGE_REALTIME_MAX_CONCURRENCY: int = 8
    XHS_MESSAGE_REALTIME_DEVICE_REQUEST_TIMEOUT_SECONDS: int = 4
    XHS_MESSAGE_REALTIME_EMPTY_COOLDOWN_SECONDS: int = 3
    XHS_MESSAGE_REALTIME_UNREACHABLE_COOLDOWN_SECONDS: int = 30
    XHS_MESSAGE_REALTIME_UNREACHABLE_MAX_COOLDOWN_SECONDS: int = 180
    XHS_MESSAGE_FULL_SYNC_ENABLED: bool = True
    XHS_MESSAGE_FULL_SYNC_CHECK_INTERVAL_SECONDS: int = 30
    XHS_MESSAGE_FULL_SYNC_MAX_AGE_SECONDS: int = 180
    XHS_MESSAGE_FULL_SYNC_COOLDOWN_SECONDS: int = 60
    XHS_MESSAGE_FULL_SYNC_URGENT_COOLDOWN_SECONDS: int = 15
    XHS_MESSAGE_FULL_SYNC_MAX_DEVICES_PER_RUN: int = 6
    XHS_MESSAGE_WAKEUP_ON_EMPTY_ENABLED: bool = False
    XHS_MESSAGE_WAKEUP_ON_EMPTY_COOLDOWN_SECONDS: int = 30
    XHS_MESSAGE_WAKEUP_ON_EMPTY_WAIT_SECONDS: int = 3
    XHS_MESSAGE_SYNC_RUN_RETENTION: int = 400
    XHS_MESSAGE_DEVICE_REQUEST_TIMEOUT_SECONDS: int = 8
    XHS_ACCOUNT_PROFILE_SYNC_ENABLED: bool = True
    XHS_ACCOUNT_PROFILE_SYNC_INTERVAL_SECONDS: int = 60
    XHS_ACCOUNT_PROFILE_SYNC_STARTUP_DELAY_SECONDS: int = 5
    XHS_ACCOUNT_PROFILE_SYNC_MAX_CONCURRENCY: int = 4
    XHS_ACCOUNT_PROFILE_AUTO_DISCOVERY_ENABLED: bool = True
    XHS_ACCOUNT_PROFILE_AUTO_DISCOVERY_MAX_AGE_SECONDS: int = 300
    XHS_ACCOUNT_PROFILE_AUTO_DISCOVERY_COOLDOWN_SECONDS: int = 45
    INBOX_ONLINE_OBSERVATION_MAX_AGE_SECONDS: int = 300
    INBOX_WORKBENCH_CACHE_TTL_SECONDS: int = 1
    XHS_AVATAR_POOL_AUTO_FILL_ENABLED: bool = True
    XHS_AVATAR_POOL_AUTO_FILL_INTERVAL_SECONDS: int = 900
    XHS_AVATAR_POOL_AUTO_FILL_STARTUP_DELAY_SECONDS: int = 8
    XHS_AVATAR_POOL_TARGET_SIZE: int = 400
    XHS_AVATAR_POOL_BATCH_SIZE: int = 24

    # 旧版 MYT SUPER SDK（仅保留兼容配置）
    MYT_SUPER_SDK_URL: str = "http://127.0.0.1:83"
    MYT_SUPER_SDK_HOST_IP: str = "127.0.0.1"
    MYT_PUBLIC_SUPER_SDK_URL: str = ""
    MYT_PUBLIC_SUPER_SDK_HOST_IP: str = ""
    MYT_LAN_SUPER_SDK_URL: str = ""
    MYT_LAN_SUPER_SDK_HOST_IP: str = ""
    MYT_SUPER_SDK_TIMEOUT: int = 20

    # Cover AI gateway
    COVER_AI_BASE_URL: str = ""
    COVER_AI_API_KEY: str = ""
    COVER_TEXT_BASE_URL: str = ""
    COVER_TEXT_API_KEY: str = ""
    COVER_IMAGE_BASE_URL: str = ""
    COVER_IMAGE_API_KEY: str = ""
    COVER_TEXT_MODEL: str = "gpt-5.4"
    COVER_IMAGE_MODEL: str = "gpt-image-2"
    COVER_IMAGE_STRICT_MODEL_MATCH: bool = True
    COVER_JSHOOK_PATH: str = str((BACKEND_DIR.parent / "jshook.py").resolve())
    COVER_AI_TIMEOUT_SECONDS: float = 60.0

    # Content studio reference parsing
    CONTENT_STUDIO_XHS_API_URL: str = ""
    CONTENT_STUDIO_XHS_API_KEY: str = ""
    XHS_HOTSPOT_SPIDER_ROOT: str = str((PROJECT_DIR.parent / "Spider_XHS").resolve())
    XHS_HOTSPOT_COOKIE: str = ""
    XHS_HOTSPOT_CHROME_PROFILE: str = ""
    XHS_HOTSPOT_AUTO_PROBE_COOKIE: bool = True
    XHS_HOTSPOT_WORKER_TIMEOUT_SECONDS: int = 180
    XHS_HOTSPOT_SEARCH_STRATEGY: str = "hybrid"
    XHS_HOTSPOT_API_BASE_URL: str = "https://edith.xiaohongshu.com"
    XHS_HOTSPOT_PROXY_URL: str = ""
    XHS_HOTSPOT_ACCOUNTS_JSON: str = ""
    XHS_BROWSER_SEARCH_ENABLED: bool = False
    XHS_BROWSER_BASE_URL: str = "https://www.rednote.com"
    XHS_BROWSER_PROFILE_DIR: str = str((BACKEND_DIR / "tmp" / "xhs-browser-profile").resolve())
    XHS_BROWSER_HEADLESS: bool = False
    XHS_BROWSER_PROXY_URL: str = ""
    XHS_BROWSER_NAV_TIMEOUT_MS: int = 45000
    XHS_BROWSER_RESULT_LIMIT: int = 24
    XHS_BROWSER_DETAIL_LIMIT: int = 8
    XHS_BROWSER_SCROLL_ROUNDS: int = 2
    XHS_BROWSER_SLOW_MO_MS: int = 0
    XHS_HOTSPOT_AUTO_ENABLED: bool = True
    XHS_HOTSPOT_AUTO_INTERVAL_SECONDS: int = 600
    XHS_HOTSPOT_AUTO_STARTUP_DELAY_SECONDS: int = 20
    XHS_HOTSPOT_AUTO_TIMEZONE: str = "Asia/Shanghai"

    # Pagination
    DEFAULT_PAGE_SIZE: int = 20
    MAX_PAGE_SIZE: int = 100

@lru_cache()
def get_settings() -> Settings:
    settings = Settings()
    settings.DATABASE_URL = _normalize_database_url(settings.DATABASE_URL)
    return settings
