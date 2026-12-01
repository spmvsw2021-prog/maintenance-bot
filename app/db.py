from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from . import config as C

engine = create_async_engine(C.DATABASE_URL, pool_pre_ping=True)
Session = async_sessionmaker(engine, expire_on_commit=False)
