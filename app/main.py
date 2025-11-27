from fastapi import FastAPI
from sqlmodel import Session
from app.database import create_db_and_tables, engine # Ajuste de import
from app.services.sync_service import sincronizar_datos
from app.routers import dashboard, evaluacion, solicitudes, faceid # <--- IMPORTAR

app = FastAPI(title="e-Apoyo Hackatec Backend")

# CORS (Importante para que Vue pueda hablar con el backend)
from fastapi.middleware.cors import CORSMiddleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], # En producción usa dominios específicos
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.on_event("startup")
def on_startup():
    create_db_and_tables()
    with Session(engine) as session:
        sincronizar_datos(session)

app.include_router(dashboard.router)
app.include_router(evaluacion.router) # <--- REGISTRAR
app.include_router(solicitudes.router)
app.include_router(faceid.router)

@app.get("/")
def read_root():
    return {"message": "API SQLModel Activa 🚀"}