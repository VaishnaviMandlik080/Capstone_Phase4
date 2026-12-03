import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import AlertRecord, DeviceRecord
from app.db.session import Base


@pytest.fixture
def saga_session_factory(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'saga_test.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)
    try:
        yield factory
    finally:
        engine.dispose()
