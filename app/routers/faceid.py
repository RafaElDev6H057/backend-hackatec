# app/api/routes/faceid.py

from fastapi import APIRouter, UploadFile, File, HTTPException, Depends
from sqlmodel import Session, select
from typing import Dict, Optional
from pydantic import BaseModel

from app.database import get_db
from app.models import Solicitud, EstadoSolicitud
from app.services.faceid_service import comparar_rostros, cargar_imagen, validar_imagen

router = APIRouter(prefix="/api/faceid", tags=["FaceID - Verificación Facial"])


# ============================================================
# SCHEMAS PYDANTIC (Validación de Requests)
# ============================================================

class VerificacionResponse(BaseModel):
    """Schema de respuesta para verificación facial"""
    match: bool
    confidence: float
    mensaje: str
    curp: str
    nombre_completo: str
    error: Optional[str] = None


# ============================================================
# ENDPOINT 1: VERIFICAR IDENTIDAD POR CURP
# ============================================================

@router.post("/verificar/{curp}", response_model=VerificacionResponse)
async def verificar_identidad_por_curp(
    curp: str,
    selfie: UploadFile = File(...),
    db: Session = Depends(get_db)
):
    """
    Verifica que la selfie coincida con la INE registrada en la solicitud.
    
    **Flujo:**
    1. Busca la solicitud por CURP
    2. Descarga la INE almacenada
    3. Compara la selfie con la INE usando Face++ API
    4. Retorna resultado con score de confianza
    
    **Args:**
    - curp: CURP del aspirante (18 caracteres)
    - selfie: Imagen de la cara del aspirante (archivo JPG/PNG)
    
    **Returns:**
    - match: True si son la misma persona (confidence >= 75%)
    - confidence: Score de similitud (0-100)
    - mensaje: Descripción del resultado
    - curp: CURP verificado
    - nombre_completo: Nombre del aspirante
    
    **Errores:**
    - 400: CURP inválido, imagen inválida o sin INE registrada
    - 404: Solicitud no encontrada
    - 500: Error del servidor o servicio de Face++
    """
    
    # ===== VALIDACIÓN 1: Formato de CURP =====
    if len(curp) != 18:
        raise HTTPException(
            status_code=400,
            detail="CURP inválido. Debe tener 18 caracteres."
        )
    
    curp = curp.upper()
    
    print(f"\n{'='*60}")
    print(f"🔍 VERIFICACIÓN FACIAL - CURP: {curp}")
    print(f"{'='*60}\n")
    
    try:
        # ===== PASO 1: Buscar solicitud por CURP =====
        print(f"📋 Buscando solicitud con CURP: {curp}")
        
        statement = select(Solicitud).where(Solicitud.curp == curp)
        solicitud = db.exec(statement).first()
        
        if not solicitud:
            print(f"❌ Solicitud no encontrada para CURP: {curp}")
            raise HTTPException(
                status_code=404,
                detail=f"No se encontró solicitud con CURP: {curp}"
            )
        
        # Construir nombre completo
        nombre_completo = f"{solicitud.nombre} {solicitud.primerApellido} {solicitud.segundoApellido or ''}".strip()
        
        print(f"✅ Solicitud encontrada: ID={solicitud.id}, {nombre_completo}")
        
        # ===== VALIDACIÓN 2: Verificar que tenga INE registrada =====
        if not solicitud.ineUrl:
            print(f"❌ No hay INE registrada para {nombre_completo}")
            raise HTTPException(
                status_code=400,
                detail="No hay INE registrada en esta solicitud. Primero sube tu INE."
            )
        
        print(f"📄 INE URL: {solicitud.ineUrl}")
        
        # ===== PASO 2: Leer bytes de la selfie =====
        print(f"📸 Procesando selfie subida...")
        
        await selfie.seek(0)
        selfie_bytes = await selfie.read()
        
        if len(selfie_bytes) == 0:
            raise HTTPException(
                status_code=400,
                detail="La selfie está vacía"
            )
        
        print(f"✅ Selfie cargada: {len(selfie_bytes)} bytes")
        
        # ✅ NUEVO: Si la selfie es PDF, convertir
        if selfie.content_type == "application/pdf" or selfie.filename.lower().endswith(".pdf"): #type: ignore
            print("📄 Selfie es PDF, convirtiendo a imagen...")
            from app.services.faceid_service import convertir_pdf_a_imagen
            selfie_bytes = convertir_pdf_a_imagen(selfie_bytes)
            if selfie_bytes is None:
                raise HTTPException(
                    status_code=400,
                    detail="Error al convertir PDF de selfie a imagen."
                )
            print(f"✅ Selfie convertida: {len(selfie_bytes)} bytes")
        
        # ===== VALIDACIÓN 3: Validar formato de selfie =====
        print(f"\n📋 Validando selfie...")
        valida, error_validacion = validar_imagen(selfie_bytes)
        if not valida:
            print(f"❌ Selfie inválida: {error_validacion}")
            raise HTTPException(
                status_code=400,
                detail=f"Selfie inválida: {error_validacion}"
            )
        print("✅ Selfie validada correctamente")
        
        # ===== PASO 3: Descargar/cargar INE =====
        print(f"\n🌐 Descargando INE desde: {solicitud.ineUrl}")
        ine_bytes = cargar_imagen(solicitud.ineUrl)
        
        if ine_bytes is None:
            print(f"❌ Error al descargar INE desde: {solicitud.ineUrl}")
            raise HTTPException(
                status_code=500,
                detail="Error al cargar la INE registrada. Contacta al administrador."
            )
        
        print(f"✅ INE descargada: {len(ine_bytes)} bytes")
        
        # ===== PASO 4: Comparar rostros con Face++ =====
        print(f"\n🔍 Comparando rostros con Face++ API...")
        resultado = comparar_rostros(ine_bytes, selfie_bytes)
        
        # ===== LOG DEL RESULTADO =====
        print(f"\n{'='*60}")
        print(f"RESULTADO DE VERIFICACIÓN")
        print(f"{'='*60}")
        print(f"CURP: {curp}")
        print(f"Nombre: {nombre_completo}")
        print(f"Match: {'✅ SÍ' if resultado['match'] else '❌ NO'}")
        print(f"Confidence: {resultado['confidence']}%")
        print(f"Mensaje: {resultado['mensaje']}")
        if resultado['error']:
            print(f"Error: {resultado['error']}")
        print(f"{'='*60}\n")
        
        # ===== RETORNAR RESPUESTA =====
        return {
            "match": resultado["match"],
            "confidence": resultado["confidence"],
            "mensaje": resultado["mensaje"],
            "curp": curp,
            "nombre_completo": nombre_completo,
            "error": resultado.get("error")
        }
        
    except HTTPException:
        # Re-lanzar excepciones HTTP
        raise
    
    except Exception as e:
        print(f"❌ Error inesperado: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=500,
            detail=f"Error interno del servidor: {str(e)}"
        )


# ============================================================
# ENDPOINT 2: VERIFICAR SIN CURP (Directo con 2 imágenes)
# ============================================================

@router.post("/verificar-directo")
async def verificar_identidad_directo(
    imagen_ine: UploadFile = File(..., description="Imagen de la INE (referencia)"),
    selfie: UploadFile = File(..., description="Imagen de la cara (selfie)")
) -> Dict:
    """
    Compara directamente dos imágenes sin buscar en la base de datos.
    Útil para pruebas o verificaciones ad-hoc del servicio.
    
    **No requiere CURP ni datos en BD.**
    
    **Args:**
    - imagen_ine: Archivo de imagen de la INE (JPG/PNG/PDF)
    - selfie: Archivo de imagen de la selfie (JPG/PNG/PDF)
    
    **Returns:**
    - match: bool
    - confidence: float (0-100)
    - mensaje: str
    - error: str | None
    """
    
    print(f"\n{'='*60}")
    print(f"🔍 VERIFICACIÓN FACIAL DIRECTA (Sin CURP)")
    print(f"{'='*60}\n")
    
    try:
        # ===== DEBUG: Info de archivos recibidos =====
        print(f"📄 Archivo INE recibido:")
        print(f"   - Filename: {imagen_ine.filename}")
        print(f"   - Content-Type: {imagen_ine.content_type}")
        
        print(f"📸 Archivo Selfie recibido:")
        print(f"   - Filename: {selfie.filename}")
        print(f"   - Content-Type: {selfie.content_type}")
        
        # ===== PASO 1: Leer bytes de ambas imágenes =====
        await imagen_ine.seek(0)
        await selfie.seek(0)
        
        ine_bytes = await imagen_ine.read()
        selfie_bytes = await selfie.read()
        
        print(f"\n📦 Bytes leídos:")
        print(f"   - INE: {len(ine_bytes)} bytes")
        print(f"   - Selfie: {len(selfie_bytes)} bytes")
        
        # Verificar que no estén vacíos
        if len(ine_bytes) == 0:
            raise HTTPException(
                status_code=400,
                detail="La imagen de INE está vacía"
            )
        
        if len(selfie_bytes) == 0:
            raise HTTPException(
                status_code=400,
                detail="La selfie está vacía"
            )
        
        # ===== PASO 2: Si es PDF, convertir a imagen =====
        # ✅ NUEVO: Conversión automática de PDF
        if imagen_ine.content_type == "application/pdf" or imagen_ine.filename.lower().endswith(".pdf"): #type: ignore
            print("📄 INE es PDF, convirtiendo a imagen...")
            from app.services.faceid_service import convertir_pdf_a_imagen
            ine_bytes = convertir_pdf_a_imagen(ine_bytes)
            if ine_bytes is None:
                raise HTTPException(
                    status_code=400,
                    detail="Error al convertir PDF de INE a imagen. Verifica que sea un PDF válido."
                )
            print(f"✅ INE convertida: {len(ine_bytes)} bytes")
        
        if selfie.content_type == "application/pdf" or selfie.filename.lower().endswith(".pdf"): #type: ignore
            print("📄 Selfie es PDF, convirtiendo a imagen...")
            from app.services.faceid_service import convertir_pdf_a_imagen
            selfie_bytes = convertir_pdf_a_imagen(selfie_bytes)
            if selfie_bytes is None:
                raise HTTPException(
                    status_code=400,
                    detail="Error al convertir PDF de selfie a imagen. Verifica que sea un PDF válido."
                )
            print(f"✅ Selfie convertida: {len(selfie_bytes)} bytes")
        
        # ===== VALIDACIÓN: Validar ambas imágenes =====
        print(f"\n📋 Validando imágenes...")
        valida_ine, error_ine = validar_imagen(ine_bytes)
        valida_selfie, error_selfie = validar_imagen(selfie_bytes)
        
        if not valida_ine:
            print(f"❌ INE inválida: {error_ine}")
            raise HTTPException(
                status_code=400,
                detail=f"INE inválida: {error_ine}"
            )
        
        if not valida_selfie:
            print(f"❌ Selfie inválida: {error_selfie}")
            raise HTTPException(
                status_code=400,
                detail=f"Selfie inválida: {error_selfie}"
            )
        
        print("✅ Ambas imágenes validadas correctamente")
        
        # ===== PASO 3: Comparar rostros =====
        print(f"\n🔍 Comparando rostros con Face++ API...")
        resultado = comparar_rostros(ine_bytes, selfie_bytes)
        
        # ===== LOG DEL RESULTADO =====
        print(f"\n{'='*60}")
        print(f"RESULTADO DE VERIFICACIÓN DIRECTA")
        print(f"{'='*60}")
        print(f"Match: {'✅ SÍ' if resultado['match'] else '❌ NO'}")
        print(f"Confidence: {resultado['confidence']}%")
        print(f"Mensaje: {resultado['mensaje']}")
        if resultado['error']:
            print(f"Error: {resultado['error']}")
        print(f"{'='*60}\n")
        
        return resultado
        
    except HTTPException:
        raise
    
    except Exception as e:
        print(f"❌ Error inesperado: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=500,
            detail=f"Error interno del servidor: {str(e)}"
        )


# ============================================================
# ENDPOINT 3: HEALTH CHECK
# ============================================================

@router.get("/health")
async def health_check():
    """
    Verifica que el servicio de FaceID esté funcionando.
    Útil para monitoreo y debugging.
    
    **Returns:**
    - status: "ok"
    - service: "FaceID"
    - message: Descripción del servicio
    """
    return {
        "status": "ok",
        "service": "FaceID",
        "message": "Servicio de verificación facial operativo",
        "api_provider": "Face++ (Megvii)",
        "confidence_threshold": 75
    }


# ============================================================
# ENDPOINT 4: ESTADÍSTICAS DE VERIFICACIONES (Opcional)
# ============================================================

@router.get("/estadisticas")
def obtener_estadisticas_faceid(db: Session = Depends(get_db)):
    """
    Obtiene estadísticas de solicitudes con INE registrada.
    Útil para monitorear el progreso de verificaciones.
    
    **Returns:**
    - Total de solicitudes
    - Solicitudes con INE
    - Solicitudes sin INE
    - Por estado
    """
    
    # Obtener todas las solicitudes
    statement = select(Solicitud)
    todas = db.exec(statement).all()
    
    # Contar con/sin INE
    con_ine = len([s for s in todas if s.ineUrl])
    sin_ine = len(todas) - con_ine
    
    # Contar por estado (solo las que tienen INE)
    por_estado = {}
    for estado in EstadoSolicitud:
        count = len([s for s in todas if s.ineUrl and s.estado == estado])
        por_estado[estado.value] = count
    
    return {
        "total_solicitudes": len(todas),
        "con_ine_registrada": con_ine,
        "sin_ine": sin_ine,
        "porcentaje_con_ine": round((con_ine / len(todas) * 100), 2) if todas else 0,
        "solicitudes_por_estado": por_estado,
        "listas_para_verificacion": con_ine
    }
