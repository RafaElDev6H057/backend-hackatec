import os
import requests
from sqlmodel import Session, select
from dotenv import load_dotenv
from app.models import Apoyo, Solicitud

load_dotenv()

TOKEN = os.getenv("AUTH_BEARER_TOKEN")
URL_APOYOS = os.getenv("API_APOYOS_URL")
URL_SOLICITUDES = os.getenv("API_SOLICITUDES_URL")

def sincronizar_datos(db: Session):
    print("🔄 Iniciando sincronización con SQLModel...")
    
    if not TOKEN:
        print("⚠️ ERROR: Falta el TOKEN en .env")
        return

    headers = {"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}

    # --- 1. Sincronizar Apoyos ---
    try:
        resp = requests.get(URL_APOYOS, headers=headers) #type: ignore
        if resp.status_code == 200:
            data = resp.json()
            lista_apoyos = data if isinstance(data, list) else data.get('content', [])
            
            nuevos = 0
            for item in lista_apoyos:
                # Sintaxis SQLModel: db.get(Modelo, pk)
                existe = db.get(Apoyo, item['id'])
                
                if not existe:
                    nuevo = Apoyo(
                        id=item['id'],
                        nombre=item['nombre'],
                        desc=item['desc'],
                        prerrequisitos=item['prerrequisitos'],
                        keywords=item['keywords'],
                        tipo=item['tipo']
                    )
                    db.add(nuevo)
                    nuevos += 1
            db.commit()
            print(f"✅ Apoyos sincronizados: {nuevos} nuevos.")
    except Exception as e:
        print(f"❌ Error apoyos: {e}")

    # --- 2. Sincronizar Solicitudes ---
    try:
        url_full = f"{URL_SOLICITUDES}?page=0&size=200"
        resp = requests.get(url_full, headers=headers)
        
        if resp.status_code == 200:
            data = resp.json()
            lista_solicitudes = data if isinstance(data, list) else data.get('content', [])
            
            nuevos = 0
            for item in lista_solicitudes:
                existe = db.get(Solicitud, item['id'])
                
                apoyo_data = item.get('apoyo')
                apoyo_id_val = apoyo_data.get('id') if isinstance(apoyo_data, dict) else None

                if not existe:
                    kws = item.get('keywords') or ""
                    nueva = Solicitud(
                        id=item['id'],
                        curp=item['curp'],
                        nombre=item['nombre'],
                        primerApellido=item['primerApellido'],
                        segundoApellido=item['segundoApellido'],
                        genero=item['genero'],
                        desc=item['desc'],
                        keywords=kws,
                        ineUrl=item['ineUrl'],
                        cvUrl=item['cvUrl'],
                        estado=item['estado'],
                        apoyo_id=apoyo_id_val
                    )
                    db.add(nueva)
                    nuevos += 1
            db.commit()
            print(f"✅ Solicitudes importadas: {nuevos} nuevas.")
    except Exception as e:
        print(f"❌ Error solicitudes: {e}")