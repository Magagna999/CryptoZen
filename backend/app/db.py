from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import ROOT, env

if env.database_url.startswith("sqlite"):
    (ROOT / "data").mkdir(exist_ok=True)
    engine = create_engine(env.database_url, connect_args={"check_same_thread": False})
else:
    engine = create_engine(env.database_url, pool_pre_ping=True)

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db():
    from . import models  # noqa: F401

    Base.metadata.create_all(engine)
