# app/routers/solicitudes.py

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form
from sqlmodel import Session, select
from typing import Optional
from app.database import get_db
from app.models import Solicitud, Apoyo, EstadoSolicitud, HistorialEstado
from app.services.ocr_service import procesar_ine, procesar_cv, validar_consistencia_documentos
from pydantic import BaseModel
import json

router = APIRouter(prefix="/api/solicitudes", tags=["Solicitudes"])

# ============================================
# SCHEMAS PYDANTIC
# ============================================

class SolicitudCreateRequest(BaseModel):
    """Schema para crear solicitud manualmente (sin OCR)"""
    curp: str
    nombre: str
    primerApellido: str
    segundoApellido: Optional[str] = None
    genero: str
    desc: str
    keywords: str
    apoyo_id: str
    ine_url: str
    cv_url: str

class SolicitudResponse(BaseModel):
    """Schema de respuesta de solicitud creada"""
    id: str
    curp: str
    nombre: str
    primerApellido: str
    segundoApellido: Optional[str]
    genero: str
    desc: str
    keywords: str
    estado: str
    apoyo_id: str
    mensaje: str

# ============================================
# ENDPOINT 1: PROCESAR DOCUMENTOS CON OCR
# ============================================

@router.post("/procesar-documentos")
async def procesar_documentos_ocr(
    apoyo_id: str = Form(...),
    ine_file: UploadFile = File(...),
    cv_file: UploadFile = File(...),
    db: Session = Depends(get_db)
):
    """
    Procesa INE y CV con OCR para extraer datos automáticamente.
    
    Este endpoint:
    1. Valida que el apoyo exista
    2. Procesa INE con OCR (extrae nombre, apellidos, CURP, género)
    3. Procesa CV con OCR (extrae descripción y keywords)
    4. Valida consistencia entre documentos
    5. Retorna los datos extraídos para pre-llenar el formulario
    
    **NO crea la solicitud todavía** - solo retorna los datos.
    El frontend mostrará los datos y el usuario confirmará/editará.
    
    Args:
        apoyo_id: ID del curso/apoyo
        ine_file: Archivo de INE (imagen o PDF)
        cv_file: Archivo de CV (imagen o PDF)
    
    Returns:
        {
            "exito": bool,
            "datos_ine": {...},
            "datos_cv": {...},
            "consistencia": {...},
            "curso": {...},
            "mensaje": str
        }
    """
    
    # ===== VALIDACIÓN 1: Verificar que el apoyo existe =====
    apoyo = db.get(Apoyo, apoyo_id)
    if not apoyo:
        raise HTTPException(
            status_code=404,
            detail=f"Apoyo con ID '{apoyo_id}' no encontrado"
        )
    
    print(f"\n{'='*60}")
    print(f"🔍 PROCESANDO DOCUMENTOS CON OCR")
    print(f"📚 Curso: {apoyo.nombre}")
    print(f"📄 INE: {ine_file.filename}")
    print(f"📄 CV: {cv_file.filename}")
    print(f"{'='*60}\n")
    
    # ===== PASO 1: Procesar INE =====
    print("📋 Procesando INE...")
    resultado_ine = await procesar_ine(ine_file)
    
    if not resultado_ine["valido"]:
        return {
            "exito": False,
            "error": f"INE no válida: {resultado_ine['error']}",
            "datos_ine": None,
            "datos_cv": None,
            "consistencia": None,
            "curso": None,
            "mensaje": "❌ La INE no pudo ser procesada. Por favor, verifica que la imagen sea legible."
        }
    
    print(f"✅ INE procesada correctamente")
    print(f"   - Nombre: {resultado_ine['datos']['nombre']} {resultado_ine['datos']['primerApellido']}")
    print(f"   - CURP: {resultado_ine['datos']['curp']}")
    
    # ===== PASO 2: Procesar CV =====
    print("\n📋 Procesando CV...")
    resultado_cv = await procesar_cv(cv_file)
    
    if not resultado_cv["valido"]:
        return {
            "exito": False,
            "error": f"CV no válido: {resultado_cv['error']}",
            "datos_ine": resultado_ine["datos"],
            "datos_cv": None,
            "consistencia": None,
            "curso": None,
            "mensaje": "⚠️ La INE es válida pero el CV no pudo ser procesado. Puedes llenar manualmente la descripción y keywords."
        }
    
    print(f"✅ CV procesado correctamente")
    print(f"   - Descripción: {resultado_cv['datos']['desc'][:50]}...")
    print(f"   - Keywords: {resultado_cv['datos']['keywords'][:50]}...")
    
    # ===== PASO 3: Validar consistencia entre documentos =====
    print("\n🔍 Validando consistencia entre documentos...")
    consistencia = await validar_consistencia_documentos(
        resultado_ine["datos"],
        resultado_cv["datos"]
    )
    
    if consistencia["consistente"]:
        print(f"✅ Documentos consistentes: {consistencia['razon']}")
    else:
        print(f"⚠️ Advertencia de consistencia: {consistencia['razon']}")
    
    # ===== RETORNAR DATOS EXTRAÍDOS =====
    print(f"\n{'='*60}")
    print("✅ PROCESAMIENTO COMPLETADO")
    print(f"{'='*60}\n")
    
    return {
        "exito": True,
        "datos_ine": resultado_ine["datos"],
        "datos_cv": resultado_cv["datos"],
        "consistencia": consistencia,
        "curso": {
            "id": apoyo.id,
            "nombre": apoyo.nombre,
            "desc": apoyo.desc,
            "keywords": apoyo.keywords
        },
        "mensaje": "✅ Documentos procesados correctamente. Verifica los datos antes de enviar."
    }

# ============================================
# ENDPOINT 2: CREAR SOLICITUD
# ============================================

@router.post("/crear", response_model=SolicitudResponse)
def crear_solicitud(
    solicitud_data: SolicitudCreateRequest,
    db: Session = Depends(get_db)
):
    """
    Crea una nueva solicitud con los datos proporcionados.
    
    Este endpoint se llama DESPUÉS de que el usuario confirme los datos
    extraídos por OCR (o los complete manualmente).
    
    Validaciones:
    - Verifica que el apoyo exista
    - Verifica que la CURP no esté duplicada
    - Crea la solicitud en estado ENVIADA
    - Registra en historial
    
    Args:
        solicitud_data: Datos de la solicitud
    
    Returns:
        Solicitud creada con mensaje de confirmación
    """
    
    # ===== VALIDACIÓN 1: Verificar que el apoyo existe =====
    apoyo = db.get(Apoyo, solicitud_data.apoyo_id)
    if not apoyo:
        raise HTTPException(
            status_code=404,
            detail=f"Apoyo con ID '{solicitud_data.apoyo_id}' no encontrado"
        )
    
    # ===== VALIDACIÓN 2: Verificar que la CURP no esté duplicada =====
    statement = select(Solicitud).where(Solicitud.curp == solicitud_data.curp)
    solicitud_existente = db.exec(statement).first()
    
    if solicitud_existente:
        raise HTTPException(
            status_code=400,
            detail=f"Ya existe una solicitud con la CURP '{solicitud_data.curp}'"
        )
    
    # ===== CREAR SOLICITUD =====
    nueva_solicitud = Solicitud(
        id=solicitud_data.curp,  # Usamos CURP como ID
        curp=solicitud_data.curp,
        nombre=solicitud_data.nombre,
        primerApellido=solicitud_data.primerApellido,
        segundoApellido=solicitud_data.segundoApellido,
        genero=solicitud_data.genero,
        desc=solicitud_data.desc,
        keywords=solicitud_data.keywords,
        ineUrl=solicitud_data.ine_url,
        cvUrl=solicitud_data.cv_url,
        apoyo_id=solicitud_data.apoyo_id,
        estado=EstadoSolicitud.ENVIADA,  # ✅ Estado inicial: ENVIADA
        match_score=0.0,
        validacion_automatica=0,
        requiere_consenso=False
    )
    
    # ===== REGISTRAR EN HISTORIAL =====
    historial = HistorialEstado(
        solicitud_id=nueva_solicitud.id,
        estado_anterior=None,
        estado_nuevo=EstadoSolicitud.ENVIADA.value,
        responsable="ASPIRANTE",
        comentario=f"Solicitud creada para el curso '{apoyo.nombre}'"
    )
    
    db.add(nueva_solicitud)
    db.add(historial)
    db.commit()
    db.refresh(nueva_solicitud)
    
    print(f"\n✅ Solicitud creada exitosamente")
    print(f"   - CURP: {nueva_solicitud.curp}")
    print(f"   - Nombre: {nueva_solicitud.nombre} {nueva_solicitud.primerApellido}")
    print(f"   - Curso: {apoyo.nombre}")
    print(f"   - Estado: {nueva_solicitud.estado.value}\n")
    
    return SolicitudResponse(
        id=nueva_solicitud.id,
        curp=nueva_solicitud.curp,
        nombre=nueva_solicitud.nombre,
        primerApellido=nueva_solicitud.primerApellido,
        segundoApellido=nueva_solicitud.segundoApellido,
        genero=nueva_solicitud.genero,#type: ignore
        desc=nueva_solicitud.desc,#type: ignore
        keywords=nueva_solicitud.keywords,#type: ignore
        estado=nueva_solicitud.estado.value, #type: ignore
        apoyo_id=nueva_solicitud.apoyo_id, #type: ignore
        mensaje=f"✅ Solicitud enviada correctamente para el curso '{apoyo.nombre}'. Tu solicitud será procesada por el sistema de IA."
    )

# ============================================
# ENDPOINT 3: LISTAR TODAS LAS SOLICITUDES
# ============================================

@router.get("/listar")
def listar_solicitudes(
    estado: Optional[str] = None,
    apoyo_id: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
    db: Session = Depends(get_db)
):
    """
    Lista todas las solicitudes con filtros opcionales.
    
    Query params:
        - estado: Filtrar por estado (ej: "ENVIADA", "VALIDADA", etc.)
        - apoyo_id: Filtrar por curso
        - limit: Número máximo de resultados (default: 100)
        - offset: Offset para paginación (default: 0)
    """
    statement = select(Solicitud)
    
    # Aplicar filtros
    if estado:
        try:
            estado_enum = EstadoSolicitud(estado)
            statement = statement.where(Solicitud.estado == estado_enum)
        except ValueError:
            raise HTTPException(400, f"Estado inválido: {estado}")
    
    if apoyo_id:
        statement = statement.where(Solicitud.apoyo_id == apoyo_id)
    
    # Paginación
    statement = statement.limit(limit).offset(offset)
    
    # Ejecutar query
    solicitudes = db.exec(statement).all()
    
    return {
        "total": len(solicitudes),
        "solicitudes": solicitudes
    }

# ============================================
# ENDPOINT 4: OBTENER DETALLE DE UNA SOLICITUD
# ============================================

@router.get("/{solicitud_id}")
def obtener_solicitud(solicitud_id: str, db: Session = Depends(get_db)):
    """
    Obtiene el detalle completo de una solicitud por ID.
    """
    solicitud = db.get(Solicitud, solicitud_id)
    
    if not solicitud:
        raise HTTPException(
            status_code=404,
            detail=f"Solicitud con ID '{solicitud_id}' no encontrada"
        )
    
    return solicitud
