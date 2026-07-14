import logging

from sqlalchemy import inspect
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import declarative_base, sessionmaker
from app.config import get_settings

try:
    from sqlalchemy.ext.asyncio import async_sessionmaker  # type: ignore
except ImportError:  # SQLAlchemy 1.4 compatibility
    def async_sessionmaker(bind, **kwargs):  # type: ignore
        return sessionmaker(bind=bind, **kwargs)

settings = get_settings()

if not getattr(settings, "SQL_ECHO", False):
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
    logging.getLogger("sqlalchemy.pool").setLevel(logging.WARNING)

# 根据数据库类型配置引擎参数
engine_kwargs = {
    "echo": bool(getattr(settings, "SQL_ECHO", False)),
}

# SQLite不支持连接池参数
if "sqlite" not in settings.DATABASE_URL:
    engine_kwargs.update({
        "pool_size": 20,
        "max_overflow": 40,
        "pool_pre_ping": True,
    })
else:
    engine_kwargs.update({
        "connect_args": {
            "timeout": 30,
        }
    })

engine = create_async_engine(settings.DATABASE_URL, **engine_kwargs)

AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)

Base = declarative_base()


def _schema_types(sync_conn):
    """Return small DDL fragments for the active database dialect."""
    is_postgres = sync_conn.dialect.name.startswith("postgresql")
    return {
        "id_pk": "SERIAL PRIMARY KEY" if is_postgres else "INTEGER PRIMARY KEY AUTOINCREMENT",
        "timestamp": "TIMESTAMP" if is_postgres else "DATETIME",
        "json": "JSONB" if is_postgres else "JSON",
    }


def _ensure_device_columns(sync_conn):
    """为旧库补齐设备表缺失字段。"""
    ddl = _schema_types(sync_conn)
    inspector = inspect(sync_conn)
    if "devices" not in inspector.get_table_names():
        return

    columns = {column["name"] for column in inspector.get_columns("devices")}

    column_sql = {
        "api_version": "ALTER TABLE devices ADD COLUMN api_version VARCHAR(10) DEFAULT 'v2'",
        "v3_bridged_mode": "ALTER TABLE devices ADD COLUMN v3_bridged_mode BOOLEAN DEFAULT FALSE",
        "proxy_ip": "ALTER TABLE devices ADD COLUMN proxy_ip VARCHAR(50)",
        "proxy_region": "ALTER TABLE devices ADD COLUMN proxy_region VARCHAR(100)",
        "sim_phone": "ALTER TABLE devices ADD COLUMN sim_phone VARCHAR(20)",
        "current_task_name": "ALTER TABLE devices ADD COLUMN current_task_name VARCHAR(200)",
        "current_task_status": "ALTER TABLE devices ADD COLUMN current_task_status VARCHAR(20)",
        "remark": "ALTER TABLE devices ADD COLUMN remark VARCHAR(500)",
        "tags": f"ALTER TABLE devices ADD COLUMN tags {ddl['json']}",
    }

    for column_name, sql in column_sql.items():
        if column_name not in columns:
            sync_conn.exec_driver_sql(sql)

    sync_conn.exec_driver_sql(
        "UPDATE devices SET api_version = COALESCE(api_version, 'v2')"
    )

    sync_conn.exec_driver_sql(
        "UPDATE devices SET v3_bridged_mode = COALESCE(v3_bridged_mode, FALSE)"
    )


def _ensure_account_columns(sync_conn):
    """为旧库补齐账号表缺失字段。"""
    ddl = _schema_types(sync_conn)
    inspector = inspect(sync_conn)
    if "accounts" not in inspector.get_table_names():
        return

    columns = {column["name"] for column in inspector.get_columns("accounts")}

    column_sql = {
        "display_name": "ALTER TABLE accounts ADD COLUMN display_name VARCHAR(100)",
        "xhs_user_id": "ALTER TABLE accounts ADD COLUMN xhs_user_id VARCHAR(100)",
        "avatar_url": "ALTER TABLE accounts ADD COLUMN avatar_url VARCHAR(1000)",
        "avatar_local_path": "ALTER TABLE accounts ADD COLUMN avatar_local_path VARCHAR(500)",
        "profile_synced_at": f"ALTER TABLE accounts ADD COLUMN profile_synced_at {ddl['timestamp']}",
        "account_state": "ALTER TABLE accounts ADD COLUMN account_state VARCHAR(32) DEFAULT 'active'",
        "is_auto_created": "ALTER TABLE accounts ADD COLUMN is_auto_created BOOLEAN DEFAULT FALSE",
        "sms_phone": "ALTER TABLE accounts ADD COLUMN sms_phone VARCHAR(20)",
        "current_ip": "ALTER TABLE accounts ADD COLUMN current_ip VARCHAR(50)",
        "proxy_region": "ALTER TABLE accounts ADD COLUMN proxy_region VARCHAR(100)",
        "risk_level": "ALTER TABLE accounts ADD COLUMN risk_level VARCHAR(20) DEFAULT 'low'",
        "remark": "ALTER TABLE accounts ADD COLUMN remark VARCHAR(500)",
        "tags": f"ALTER TABLE accounts ADD COLUMN tags {ddl['json']}",
        "last_active_at": f"ALTER TABLE accounts ADD COLUMN last_active_at {ddl['timestamp']}",
        "last_message_at": f"ALTER TABLE accounts ADD COLUMN last_message_at {ddl['timestamp']}",
        "unread_message_count": "ALTER TABLE accounts ADD COLUMN unread_message_count INTEGER DEFAULT 0",
        "last_runtime_slot_id": "ALTER TABLE accounts ADD COLUMN last_runtime_slot_id INTEGER",
        "last_runtime_cloud_id": "ALTER TABLE accounts ADD COLUMN last_runtime_cloud_id INTEGER",
        "data_freshness": "ALTER TABLE accounts ADD COLUMN data_freshness VARCHAR(16) DEFAULT 'offline'",
        "profile_source": "ALTER TABLE accounts ADD COLUMN profile_source VARCHAR(32)",
        "last_profile_source_at": f"ALTER TABLE accounts ADD COLUMN last_profile_source_at {ddl['timestamp']}",
    }

    for column_name, sql in column_sql.items():
        if column_name not in columns:
            sync_conn.exec_driver_sql(sql)

    if "xhs_user_id" in columns and "xhs_id" in columns:
        sync_conn.exec_driver_sql(
            "UPDATE accounts SET xhs_user_id = COALESCE(xhs_user_id, xhs_id)"
        )
    elif "xhs_user_id" not in columns and "xhs_id" in columns:
        sync_conn.exec_driver_sql(
            "UPDATE accounts SET xhs_user_id = xhs_id WHERE xhs_user_id IS NULL"
        )

    sync_conn.exec_driver_sql(
        "UPDATE accounts SET display_name = COALESCE(display_name, nickname)"
    )

    sync_conn.exec_driver_sql(
        "UPDATE accounts SET risk_level = COALESCE(risk_level, 'low')"
    )
    sync_conn.exec_driver_sql(
        "UPDATE accounts SET is_auto_created = COALESCE(is_auto_created, FALSE)"
    )
    sync_conn.exec_driver_sql(
        "UPDATE accounts SET account_state = COALESCE(account_state, 'active')"
    )
    sync_conn.exec_driver_sql(
        "UPDATE accounts SET unread_message_count = COALESCE(unread_message_count, 0)"
    )
    sync_conn.exec_driver_sql(
        "UPDATE accounts SET data_freshness = COALESCE(data_freshness, 'offline')"
    )


def _ensure_batch_task_tables(sync_conn):
    """补齐批量任务表，兼容旧库直接启动。"""
    ddl = _schema_types(sync_conn)
    sync_conn.exec_driver_sql(
        f"""
        CREATE TABLE IF NOT EXISTS batch_tasks (
            id {ddl['id_pk']},
            batch_id VARCHAR(100) NOT NULL UNIQUE,
            task_type VARCHAR(50) NOT NULL,
            total_count INTEGER DEFAULT 0,
            success_count INTEGER DEFAULT 0,
            failed_count INTEGER DEFAULT 0,
            running_count INTEGER DEFAULT 0,
            progress_percentage FLOAT DEFAULT 0,
            status VARCHAR(20) DEFAULT 'pending',
            config {ddl['json']},
            summary VARCHAR(500),
            created_by VARCHAR(100),
            created_at {ddl['timestamp']} DEFAULT CURRENT_TIMESTAMP,
            started_at {ddl['timestamp']},
            completed_at {ddl['timestamp']},
            updated_at {ddl['timestamp']} DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    sync_conn.exec_driver_sql(
        f"""
        CREATE TABLE IF NOT EXISTS task_progress (
            id {ddl['id_pk']},
            task_id INTEGER NOT NULL,
            device_id INTEGER,
            account_id INTEGER,
            status VARCHAR(20) DEFAULT 'pending',
            progress INTEGER DEFAULT 0,
            message VARCHAR(500),
            started_at {ddl['timestamp']},
            completed_at {ddl['timestamp']},
            created_at {ddl['timestamp']} DEFAULT CURRENT_TIMESTAMP,
            updated_at {ddl['timestamp']} DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(task_id) REFERENCES batch_tasks(id),
            FOREIGN KEY(device_id) REFERENCES devices(id),
            FOREIGN KEY(account_id) REFERENCES accounts(id)
        )
        """
    )
    sync_conn.exec_driver_sql(
        f"""
        CREATE TABLE IF NOT EXISTS task_progress_logs (
            id {ddl['id_pk']},
            task_progress_id INTEGER NOT NULL,
            task_id INTEGER NOT NULL,
            device_id INTEGER,
            stage VARCHAR(80),
            status VARCHAR(20) DEFAULT 'running',
            progress INTEGER DEFAULT 0,
            message VARCHAR(500),
            payload {ddl['json']},
            created_at {ddl['timestamp']} DEFAULT CURRENT_TIMESTAMP,
            updated_at {ddl['timestamp']} DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(task_progress_id) REFERENCES task_progress(id),
            FOREIGN KEY(task_id) REFERENCES batch_tasks(id),
            FOREIGN KEY(device_id) REFERENCES devices(id)
        )
        """
    )
    sync_conn.exec_driver_sql(
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_batch_tasks_batch_id ON batch_tasks(batch_id)"
    )
    sync_conn.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_batch_tasks_status ON batch_tasks(status)"
    )
    sync_conn.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_batch_tasks_created_at ON batch_tasks(created_at)"
    )
    sync_conn.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_task_progress_task_id ON task_progress(task_id)"
    )
    sync_conn.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_task_progress_device_id ON task_progress(device_id)"
    )
    sync_conn.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_task_progress_status ON task_progress(status)"
    )
    sync_conn.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_task_progress_logs_progress_id ON task_progress_logs(task_progress_id)"
    )
    sync_conn.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_task_progress_logs_task_id ON task_progress_logs(task_id)"
    )
    sync_conn.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_task_progress_logs_device_id ON task_progress_logs(device_id)"
    )

    inspector = inspect(sync_conn)

    batch_columns = {column["name"] for column in inspector.get_columns("batch_tasks")}
    batch_column_sql = {
        "summary": "ALTER TABLE batch_tasks ADD COLUMN summary VARCHAR(500)",
        "created_by": "ALTER TABLE batch_tasks ADD COLUMN created_by VARCHAR(100)",
        "started_at": f"ALTER TABLE batch_tasks ADD COLUMN started_at {ddl['timestamp']}",
        "completed_at": f"ALTER TABLE batch_tasks ADD COLUMN completed_at {ddl['timestamp']}",
        "updated_at": f"ALTER TABLE batch_tasks ADD COLUMN updated_at {ddl['timestamp']} DEFAULT CURRENT_TIMESTAMP",
        "running_count": "ALTER TABLE batch_tasks ADD COLUMN running_count INTEGER DEFAULT 0",
        "progress_percentage": "ALTER TABLE batch_tasks ADD COLUMN progress_percentage FLOAT DEFAULT 0",
        "config": f"ALTER TABLE batch_tasks ADD COLUMN config {ddl['json']}",
    }

    for column_name, sql in batch_column_sql.items():
        if column_name not in batch_columns:
            sync_conn.exec_driver_sql(sql)

    progress_columns = {column["name"] for column in inspector.get_columns("task_progress")}
    progress_column_sql = {
        "account_id": "ALTER TABLE task_progress ADD COLUMN account_id INTEGER",
        "message": "ALTER TABLE task_progress ADD COLUMN message VARCHAR(500)",
        "started_at": f"ALTER TABLE task_progress ADD COLUMN started_at {ddl['timestamp']}",
        "completed_at": f"ALTER TABLE task_progress ADD COLUMN completed_at {ddl['timestamp']}",
        "updated_at": f"ALTER TABLE task_progress ADD COLUMN updated_at {ddl['timestamp']} DEFAULT CURRENT_TIMESTAMP",
    }

    for column_name, sql in progress_column_sql.items():
        if column_name not in progress_columns:
            sync_conn.exec_driver_sql(sql)

    sync_conn.exec_driver_sql(
        "UPDATE batch_tasks SET total_count = COALESCE(total_count, 0)"
    )
    sync_conn.exec_driver_sql(
        "UPDATE batch_tasks SET success_count = COALESCE(success_count, 0)"
    )
    sync_conn.exec_driver_sql(
        "UPDATE batch_tasks SET failed_count = COALESCE(failed_count, 0)"
    )
    sync_conn.exec_driver_sql(
        "UPDATE batch_tasks SET running_count = COALESCE(running_count, 0)"
    )
    sync_conn.exec_driver_sql(
        "UPDATE batch_tasks SET progress_percentage = COALESCE(progress_percentage, 0)"
    )
    sync_conn.exec_driver_sql(
        "UPDATE batch_tasks SET status = COALESCE(status, 'pending')"
    )
    sync_conn.exec_driver_sql(
        "UPDATE task_progress SET progress = COALESCE(progress, 0)"
    )
    sync_conn.exec_driver_sql(
        "UPDATE task_progress SET status = COALESCE(status, 'pending')"
    )


def _ensure_note_dispatch_tables(sync_conn):
    """记录创作端单笔记单账号发布指派，强制一篇笔记只能绑定一个账号。"""
    ddl = _schema_types(sync_conn)
    sync_conn.exec_driver_sql(
        f"""
        CREATE TABLE IF NOT EXISTS note_publish_dispatches (
            id {ddl['id_pk']},
            client_note_id VARCHAR(191) NOT NULL UNIQUE,
            source_project_id VARCHAR(191),
            source_project_name VARCHAR(255),
            account_id INTEGER NOT NULL,
            account_name VARCHAR(255),
            title VARCHAR(255),
            batch_id VARCHAR(100),
            status VARCHAR(32) DEFAULT 'queued',
            attempt_count INTEGER DEFAULT 1,
            note_link VARCHAR(1000),
            error_message VARCHAR(1000),
            payload {ddl['json']},
            published_at {ddl['timestamp']},
            created_at {ddl['timestamp']} DEFAULT CURRENT_TIMESTAMP,
            updated_at {ddl['timestamp']} DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(account_id) REFERENCES accounts(id)
        )
        """
    )
    sync_conn.exec_driver_sql(
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_note_publish_dispatches_client_note_id ON note_publish_dispatches(client_note_id)"
    )
    sync_conn.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_note_publish_dispatches_account_id ON note_publish_dispatches(account_id)"
    )
    sync_conn.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_note_publish_dispatches_batch_id ON note_publish_dispatches(batch_id)"
    )

    inspector = inspect(sync_conn)
    if 'note_publish_dispatches' not in inspector.get_table_names():
        return

    columns = {column['name'] for column in inspector.get_columns('note_publish_dispatches')}
    column_sql = {
        'source_project_id': "ALTER TABLE note_publish_dispatches ADD COLUMN source_project_id VARCHAR(191)",
        'source_project_name': "ALTER TABLE note_publish_dispatches ADD COLUMN source_project_name VARCHAR(255)",
        'account_name': "ALTER TABLE note_publish_dispatches ADD COLUMN account_name VARCHAR(255)",
        'title': "ALTER TABLE note_publish_dispatches ADD COLUMN title VARCHAR(255)",
        'batch_id': "ALTER TABLE note_publish_dispatches ADD COLUMN batch_id VARCHAR(100)",
        'status': "ALTER TABLE note_publish_dispatches ADD COLUMN status VARCHAR(32) DEFAULT 'queued'",
        'attempt_count': "ALTER TABLE note_publish_dispatches ADD COLUMN attempt_count INTEGER DEFAULT 1",
        'note_link': "ALTER TABLE note_publish_dispatches ADD COLUMN note_link VARCHAR(1000)",
        'error_message': "ALTER TABLE note_publish_dispatches ADD COLUMN error_message VARCHAR(1000)",
        'payload': f"ALTER TABLE note_publish_dispatches ADD COLUMN payload {ddl['json']}",
        'published_at': f"ALTER TABLE note_publish_dispatches ADD COLUMN published_at {ddl['timestamp']}",
        'updated_at': f"ALTER TABLE note_publish_dispatches ADD COLUMN updated_at {ddl['timestamp']} DEFAULT CURRENT_TIMESTAMP",
    }
    for column_name, sql in column_sql.items():
        if column_name not in columns:
            sync_conn.exec_driver_sql(sql)

    sync_conn.exec_driver_sql(
        "UPDATE note_publish_dispatches SET status = COALESCE(status, 'queued')"
    )
    sync_conn.exec_driver_sql(
        "UPDATE note_publish_dispatches SET attempt_count = COALESCE(attempt_count, 1)"
    )


def _ensure_content_studio_columns(sync_conn):
    ddl = _schema_types(sync_conn)
    inspector = inspect(sync_conn)
    if "content_drafts" not in inspector.get_table_names():
        return

    columns = {column["name"] for column in inspector.get_columns("content_drafts")}
    column_sql = {
        "image_generation_meta_json": f"ALTER TABLE content_drafts ADD COLUMN image_generation_meta_json {ddl['json']}",
    }
    for column_name, sql in column_sql.items():
        if column_name not in columns:
            sync_conn.exec_driver_sql(sql)


def _ensure_account_profile_observation_indexes(sync_conn):
    inspector = inspect(sync_conn)
    if "account_profile_observations" not in inspector.get_table_names():
        return
    sync_conn.exec_driver_sql(
        """
        CREATE INDEX IF NOT EXISTS ix_account_profile_observations_account_recent
        ON account_profile_observations(account_id, observed_at DESC, id DESC)
        """
    )


def _ensure_proxy_order_lease_tables(sync_conn):
    """为跨计划代理 order 调度补齐统一租约表。"""
    sync_conn.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS proxy_order_leases (
            order_id INTEGER PRIMARY KEY,
            owner_type VARCHAR(64) NOT NULL,
            owner_key VARCHAR(191) NOT NULL,
            holder_label VARCHAR(255),
            cloud_name VARCHAR(255),
            slot_index INTEGER,
            lease_reason VARCHAR(255),
            lease_meta TEXT,
            last_proxy_ip VARCHAR(64),
            acquired_at VARCHAR(32) NOT NULL,
            updated_at VARCHAR(32) NOT NULL,
            expires_at VARCHAR(32) NOT NULL
        )
        """
    )
    sync_conn.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_proxy_order_leases_owner_key ON proxy_order_leases(owner_key)"
    )
    sync_conn.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_proxy_order_leases_expires_at ON proxy_order_leases(expires_at)"
    )

    inspector = inspect(sync_conn)
    if "proxy_order_leases" not in inspector.get_table_names():
        return

    columns = {column["name"] for column in inspector.get_columns("proxy_order_leases")}
    column_sql = {
        "holder_label": "ALTER TABLE proxy_order_leases ADD COLUMN holder_label VARCHAR(255)",
        "cloud_name": "ALTER TABLE proxy_order_leases ADD COLUMN cloud_name VARCHAR(255)",
        "slot_index": "ALTER TABLE proxy_order_leases ADD COLUMN slot_index INTEGER",
        "lease_reason": "ALTER TABLE proxy_order_leases ADD COLUMN lease_reason VARCHAR(255)",
        "lease_meta": "ALTER TABLE proxy_order_leases ADD COLUMN lease_meta TEXT",
        "last_proxy_ip": "ALTER TABLE proxy_order_leases ADD COLUMN last_proxy_ip VARCHAR(64)",
        "acquired_at": "ALTER TABLE proxy_order_leases ADD COLUMN acquired_at VARCHAR(32)",
        "updated_at": "ALTER TABLE proxy_order_leases ADD COLUMN updated_at VARCHAR(32)",
        "expires_at": "ALTER TABLE proxy_order_leases ADD COLUMN expires_at VARCHAR(32)",
    }
    for column_name, sql in column_sql.items():
        if column_name not in columns:
            sync_conn.exec_driver_sql(sql)


async def ensure_database_schema():
    import app.models  # noqa: F401

    async with engine.begin() as conn:
        if "sqlite" in settings.DATABASE_URL:
            await conn.exec_driver_sql("PRAGMA journal_mode=WAL")
            await conn.exec_driver_sql("PRAGMA synchronous=NORMAL")
            await conn.exec_driver_sql("PRAGMA busy_timeout=30000")
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_ensure_device_columns)
        await conn.run_sync(_ensure_account_columns)
        await conn.run_sync(_ensure_batch_task_tables)
        await conn.run_sync(_ensure_note_dispatch_tables)
        await conn.run_sync(_ensure_content_studio_columns)
        await conn.run_sync(_ensure_account_profile_observation_indexes)
        await conn.run_sync(_ensure_proxy_order_lease_tables)


async def get_db():
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()
