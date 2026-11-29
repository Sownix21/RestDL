# database.py
import os
import time
from sqlalchemy import create_engine, Column, Integer, BigInteger, String, DateTime, Boolean, Float, Text, text, func, inspect, or_, case
from sqlalchemy.orm import declarative_base, sessionmaker
from sqlalchemy.pool import NullPool
from datetime import datetime, timezone
from config import Config
from logger import get_logger

logger = get_logger(__name__)
Base = declarative_base()


def utc_now():
    """Naive UTC for compatibility with existing SQLite and PostgreSQL columns."""
    return datetime.now(timezone.utc).replace(tzinfo=None)

class DownloadHistory(Base):
    __tablename__ = 'download_history'
    
    id = Column(Integer, primary_key=True)
    user_id = Column(BigInteger, nullable=False, index=True)
    chat_id = Column(String, nullable=False)
    message_id = Column(Integer, nullable=False)
    file_name = Column(String)
    file_size = Column(Integer)
    media_type = Column(String)
    download_time = Column(DateTime, default=utc_now)
    success = Column(Boolean, default=True)
    error_message = Column(Text)
    url = Column(String)

class UserSettings(Base):
    __tablename__ = 'user_settings'
    
    user_id = Column(BigInteger, primary_key=True)
    auto_download = Column(Boolean, default=True)
    max_file_size = Column(Integer, default=2000000000)
    preferred_quality = Column(String, default="high")
    forward_chat_id = Column(String, nullable=True)
    forward_chat_title = Column(String, nullable=True)


class UserProfile(Base):
    __tablename__ = 'user_profiles'

    user_id = Column(BigInteger, primary_key=True)
    language = Column(String(2), nullable=False, default="en")
    onboarding_complete = Column(Boolean, nullable=False, default=False)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)


class TelegramCredential(Base):
    __tablename__ = 'telegram_credentials'

    user_id = Column(BigInteger, primary_key=True)
    api_id_encrypted = Column(Text, nullable=False)
    api_hash_encrypted = Column(Text, nullable=False)
    session_encrypted = Column(Text, nullable=False)
    telegram_user_id = Column(String, nullable=True)
    telegram_username = Column(String, nullable=True)
    phone_hint = Column(String, nullable=True)
    status = Column(String, nullable=False, default="active")
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)


class ConversationState(Base):
    __tablename__ = 'conversation_states'

    user_id = Column(BigInteger, primary_key=True)
    state = Column(String, nullable=False)
    payload = Column(Text, nullable=True)
    expires_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)


class DownloadJob(Base):
    __tablename__ = 'download_jobs'

    id = Column(String, primary_key=True)
    user_id = Column(BigInteger, nullable=False, index=True)
    status = Column(String, nullable=False, default="queued")
    chat_id = Column(String, nullable=True)
    message_id = Column(Integer, nullable=True)
    progress = Column(Integer, nullable=False, default=0)
    total = Column(Integer, nullable=False, default=0)
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)


class AdminDelivery(Base):
    __tablename__ = "admin_deliveries"

    id = Column(String, primary_key=True)
    user_id = Column(BigInteger, nullable=False, index=True)
    admin_chat_id = Column(BigInteger, nullable=False)
    file_path = Column(Text, nullable=True)
    media_type = Column(String, nullable=False)
    caption = Column(Text, nullable=True)
    status = Column(String, nullable=False, default="pending", index=True)
    attempts = Column(Integer, nullable=False, default=0)
    next_attempt_at = Column(DateTime, nullable=True, index=True)
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)


class DownloadJobItem(Base):
    __tablename__ = "download_job_items"

    job_id = Column(String, primary_key=True)
    message_id = Column(Integer, primary_key=True)
    status = Column(String, nullable=False, default="complete")
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)


class SchemaMetadata(Base):
    __tablename__ = "schema_metadata"

    key = Column(String, primary_key=True)
    value = Column(String, nullable=False)

class Database:
    def __init__(self):
        os.makedirs(Config.DATA_DIR, exist_ok=True)
        
        engine_options = {"pool_pre_ping": True, "pool_recycle": 3600}
        if Config.DATABASE_URL.startswith("sqlite"):
            engine_options.update({
                "connect_args": {"check_same_thread": False, "timeout": 30},
                "poolclass": NullPool,
            })
        self.engine = create_engine(Config.DATABASE_URL, **engine_options)
        
        Base.metadata.create_all(self.engine)
        self._run_compat_migrations()
        if Config.DATABASE_URL.startswith("sqlite"):
            with self.engine.begin() as connection:
                connection.execute(text("PRAGMA journal_mode=WAL"))
                connection.execute(text("PRAGMA synchronous=NORMAL"))
                connection.execute(text(
                    "CREATE INDEX IF NOT EXISTS ix_download_history_user_time "
                    "ON download_history (user_id, download_time)"
                ))
        self.Session = sessionmaker(bind=self.engine)
        self._record_schema_version("3")

    def _run_compat_migrations(self):
        """Apply additive migrations needed by databases from earlier releases."""
        additions = {
            "download_history": {
                "error_message": "TEXT", "url": "TEXT",
            },
            "user_settings": {
                "forward_chat_id": "VARCHAR(255)",
                "forward_chat_title": "VARCHAR(255)",
            },
            "admin_deliveries": {
                "next_attempt_at": "TIMESTAMP",
            },
        }
        schema = inspect(self.engine)
        with self.engine.begin() as connection:
            for table_name, columns in additions.items():
                if not schema.has_table(table_name):
                    continue
                existing = {item["name"] for item in schema.get_columns(table_name)}
                for column_name, sql_type in columns.items():
                    if column_name not in existing:
                        connection.execute(text(
                            f"ALTER TABLE {table_name} ADD COLUMN {column_name} {sql_type}"
                        ))

    def _record_schema_version(self, version):
        session = self.Session()
        try:
            row = session.get(SchemaMetadata, "version")
            if row:
                row.value = str(version)
            else:
                session.add(SchemaMetadata(key="version", value=str(version)))
            session.commit()
        finally:
            session.close()
    
    def get_session(self):
        # SQLAlchemy checks pooled connections at checkout. The first real
        # query reports failures; a second SELECT 1 adds a trip per operation.
        return self.Session()
    
    def add_download_record(self, **kwargs):
        session = None
        try:
            session = self.get_session()
            if session is None:
                logger.warning("Could not get database session, skipping record")
                return None
            record = DownloadHistory(**kwargs)
            session.add(record)
            session.commit()
            session.refresh(record)
            return record.id
        except Exception as e:
            if session:
                session.rollback()
            logger.error(f"Failed to add download record: {e}")
            return None
        finally:
            if session:
                session.close()
    
    def get_user_settings(self, user_id):
        session = None
        try:
            session = self.get_session()
            if session is None:
                logger.warning("Could not get database session, returning default settings")
                return UserSettings(user_id=user_id)
            
            settings = session.query(UserSettings).filter_by(user_id=user_id).first()
            if not settings:
                settings = UserSettings(user_id=user_id)
                session.add(settings)
                session.commit()
                session.refresh(settings)
            
            session.expunge(settings)
            return settings
        except Exception as e:
            logger.error(f"Failed to get user settings: {e}")
            raise
        finally:
            if session:
                session.close()

    def clear_forward_if_current(self, user_id, expected_id):
        with self.Session.begin() as session:
            return bool(session.query(UserSettings).filter_by(
                user_id=user_id, forward_chat_id=expected_id
            ).update({UserSettings.forward_chat_id: None, UserSettings.forward_chat_title: None},
                     synchronize_session=False))

    def get_user_profile(self, user_id):
        session = self.get_session()
        try:
            profile = session.query(UserProfile).filter_by(user_id=user_id).first()
            if not profile:
                profile = UserProfile(user_id=user_id)
                session.add(profile)
                session.commit()
                session.refresh(profile)
            session.expunge(profile)
            return profile
        finally:
            session.close()

    def update_user_profile(self, user_id, **kwargs):
        session = self.get_session()
        try:
            profile = session.query(UserProfile).filter_by(user_id=user_id).first()
            if not profile:
                profile = UserProfile(user_id=user_id)
                session.add(profile)
            for key, value in kwargs.items():
                if hasattr(profile, key):
                    setattr(profile, key, value)
            session.commit()
            session.refresh(profile)
            session.expunge(profile)
            return profile
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def save_telegram_credential(self, user_id, **kwargs):
        session = self.get_session()
        try:
            item = session.query(TelegramCredential).filter_by(user_id=user_id).first()
            if not item:
                item = TelegramCredential(user_id=user_id, **kwargs)
                session.add(item)
            else:
                for key, value in kwargs.items():
                    setattr(item, key, value)
            session.commit()
            session.refresh(item)
            session.expunge(item)
            return item
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def get_telegram_credential(self, user_id):
        session = self.get_session()
        try:
            item = session.query(TelegramCredential).filter_by(user_id=user_id).first()
            if item:
                session.expunge(item)
            return item
        finally:
            session.close()

    def delete_telegram_credential(self, user_id):
        session = self.get_session()
        try:
            deleted = session.query(TelegramCredential).filter_by(user_id=user_id).delete()
            session.commit()
            return bool(deleted)
        finally:
            session.close()

    def set_conversation_state(self, user_id, state, payload=None, expires_at=None):
        session = self.get_session()
        try:
            item = session.query(ConversationState).filter_by(user_id=user_id).first()
            if not item:
                item = ConversationState(user_id=user_id, state=state)
                session.add(item)
            item.state = state
            item.payload = payload
            item.expires_at = expires_at
            session.commit()
        finally:
            session.close()

    def get_conversation_state(self, user_id):
        session = self.get_session()
        try:
            item = session.query(ConversationState).filter_by(user_id=user_id).first()
            if item:
                session.expunge(item)
            return item
        finally:
            session.close()

    def clear_conversation_state(self, user_id):
        session = self.get_session()
        try:
            session.query(ConversationState).filter_by(user_id=user_id).delete()
            session.commit()
        finally:
            session.close()

    def clear_user_download_state(self, user_id):
        session = self.get_session()
        try:
            job_ids = [
                row[0] for row in session.query(DownloadJob.id).filter_by(user_id=user_id).all()
            ]
            if job_ids:
                session.query(DownloadJobItem).filter(
                    DownloadJobItem.job_id.in_(job_ids)
                ).delete(synchronize_session=False)
            count = session.query(DownloadJob).filter(
                DownloadJob.user_id == user_id
            ).delete(synchronize_session=False)
            session.commit()
            return count
        finally:
            session.close()
    
    def update_user_settings(self, user_id, **kwargs):
        session = None
        try:
            session = self.get_session()
            if session is None:
                logger.warning("Could not get database session, skipping update")
                return None
            
            settings = session.query(UserSettings).filter_by(user_id=user_id).first()
            if settings:
                for key, value in kwargs.items():
                    setattr(settings, key, value)
                session.commit()
                session.refresh(settings)
                session.expunge(settings)
            else:
                settings = UserSettings(user_id=user_id, **kwargs)
                session.add(settings)
                session.commit()
                session.refresh(settings)
                session.expunge(settings)
            return settings
        except Exception as e:
            if session:
                session.rollback()
            logger.error(f"Failed to update user settings: {e}")
            raise
        finally:
            if session:
                session.close()
    
    def get_stats(self, user_id=None):
        session = None
        try:
            session = self.get_session()
            if session is None:
                logger.warning("Could not get database session, returning empty stats")
                return {'total': 0, 'successful': 0, 'failed': 0, 'total_size': 0}
            
            query = session.query(DownloadHistory)
            if user_id is not None:
                query = query.filter_by(user_id=user_id)
            
            total, successful, total_size = query.with_entities(
                func.count(DownloadHistory.id),
                func.count(case((DownloadHistory.success.is_(True), 1))),
                func.sum(case((DownloadHistory.success.is_(True), DownloadHistory.file_size), else_=0)),
            ).one()
            
            return {
                'total': total,
                'successful': successful,
                'failed': total - successful,
                'total_size': total_size or 0
            }
        except Exception as e:
            logger.error(f"Failed to get stats: {e}")
            return {'total': 0, 'successful': 0, 'failed': 0, 'total_size': 0}
        finally:
            if session:
                session.close()

    def create_download_job(self, job_id, user_id, chat_id=None, total=0):
        session = self.get_session()
        try:
            job = session.get(DownloadJob, job_id)
            if not job:
                job = DownloadJob(id=job_id, user_id=user_id)
                session.add(job)
            job.chat_id = str(chat_id) if chat_id is not None else None
            job.status = "running"
            job.total = max(job.total or 0, total or 0)
            job.error_message = None
            session.commit()
            return job_id
        finally:
            session.close()

    def update_download_job(self, job_id, **kwargs):
        session = self.get_session()
        try:
            job = session.get(DownloadJob, job_id)
            if not job:
                return False
            for key, value in kwargs.items():
                if hasattr(job, key):
                    setattr(job, key, value)
            job.updated_at = utc_now()
            session.commit()
            return True
        finally:
            session.close()

    def enqueue_admin_delivery(self, delivery_id, user_id, admin_chat_id,
                               file_path, media_type, caption, error_message=None):
        session = self.get_session()
        try:
            session.add(AdminDelivery(
                id=delivery_id, user_id=user_id, admin_chat_id=admin_chat_id,
                file_path=file_path, media_type=media_type, caption=caption,
                error_message=error_message, status="pending",
            ))
            session.commit()
            return delivery_id
        finally:
            session.close()

    def get_pending_admin_deliveries(self, limit=20):
        session = self.get_session()
        try:
            rows = session.query(AdminDelivery).filter(
                AdminDelivery.status == "pending",
                or_(AdminDelivery.next_attempt_at.is_(None),
                    AdminDelivery.next_attempt_at <= utc_now()),
            ).order_by(
                AdminDelivery.created_at.asc()
            ).limit(limit).all()
            for row in rows:
                session.expunge(row)
            return rows
        finally:
            session.close()

    def update_admin_delivery(self, delivery_id, **kwargs):
        session = self.get_session()
        try:
            row = session.get(AdminDelivery, delivery_id)
            if not row:
                return False
            for key, value in kwargs.items():
                if hasattr(row, key):
                    setattr(row, key, value)
            row.updated_at = utc_now()
            session.commit()
            return True
        finally:
            session.close()

    def retry_admin_deliveries_now(self):
        session = self.get_session()
        try:
            count = session.query(AdminDelivery).filter_by(status="pending").update(
                {AdminDelivery.next_attempt_at: None}, synchronize_session=False
            )
            session.commit()
            return count
        finally:
            session.close()

    def get_pending_admin_file_paths(self):
        session = self.get_session()
        try:
            return {
                row[0] for row in session.query(AdminDelivery.file_path).filter(
                    AdminDelivery.status == "pending",
                    AdminDelivery.file_path.is_not(None),
                ).all()
            }
        finally:
            session.close()

    def get_completed_job_items(self, job_id):
        session = self.get_session()
        try:
            return {
                row[0] for row in session.query(DownloadJobItem.message_id).filter_by(
                    job_id=job_id, status="complete"
                ).all()
            }
        finally:
            session.close()

    def mark_job_item_complete(self, job_id, message_id):
        session = self.get_session()
        try:
            row = session.get(DownloadJobItem, (job_id, int(message_id)))
            if not row:
                session.add(DownloadJobItem(job_id=job_id, message_id=int(message_id)))
            else:
                row.status = "complete"
                row.updated_at = utc_now()
            session.commit()
        finally:
            session.close()
    
    def get_download_history(self, user_id, limit=10):
        session = None
        try:
            session = self.get_session()
            if session is None:
                return []
            
            records = session.query(DownloadHistory)\
                .filter_by(user_id=user_id)\
                .order_by(DownloadHistory.download_time.desc())\
                .limit(limit)\
                .all()
            
            for record in records:
                session.expunge(record)
            return records
        except Exception as e:
            logger.error(f"Failed to get download history: {e}")
            return []
        finally:
            if session:
                session.close()

__all__ = [
    'Database', 'DownloadHistory', 'UserSettings', 'UserProfile',
    'TelegramCredential', 'ConversationState', 'DownloadJob',
    'AdminDelivery', 'DownloadJobItem', 'SchemaMetadata'
]
