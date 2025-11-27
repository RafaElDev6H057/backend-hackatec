from sqlmodel import SQLModel, create_engine, Session

SQLITE_FILE_NAME = "hackatec.db"
DATABASE_URL = f"sqlite:///{SQLITE_FILE_NAME}"

# check_same_thread=False es necesario para SQLite con FastAPI
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})

def get_db():
    with Session(engine) as session:
        yield session

def create_db_and_tables():
    SQLModel.metadata.create_all(engine)