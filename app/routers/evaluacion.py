# app/routers/evaluacion.py

from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session, select
from typing import List, Optional
from pydantic import BaseModel
import json
from app.database import get_db
from app.models import Solicitud, Apoyo, HistorialEstado, EstadoSolicitud

router = APIRouter(prefix="/api/evaluacion", tags=["Módulo B: Evaluación"])


# ============================================================
# SCHEMAS PYDANTIC (Validación de Requests)
# ============================================================

class DictamenRequest(BaseModel):
    """Schema para recibir el dictamen del evaluador desde el Frontend"""
    solicitud_id: str
    nuevo_estado: str  # "APROBADA" o "NO_CUMPLE_PERFIL"
    comentarios: str


class AsignacionRequest(BaseModel):
    """Schema para asignación automática de evaluadores"""
    evaluadores: List[str]  # Lista de IDs de evaluadores


# ============================================================
# ENDPOINT 1: ASIGNACIÓN AUTOMÁTICA Y EQUITATIVA
# ============================================================

@router.post("/asignar-automaticamente")
def asignar_solicitudes(request: AsignacionRequest, db: Session = Depends(get_db)):
    """
    Reparte las solicitudes en estado VALIDADA equitativamente entre evaluadores.
    Usa algoritmo Round-Robin para distribución justa.
    
    Ejemplo de uso:
    POST /api/evaluacion/asignar-automaticamente
    Body: {"evaluadores": ["evaluador1", "evaluador2", "evaluador3"]}
    """
    evaluadores = request.evaluadores
    
    if not evaluadores or len(evaluadores) == 0:
        raise HTTPException(400, "Debe proporcionar al menos un evaluador")
    
    # Buscar solicitudes VALIDADA sin evaluador asignado
    statement = select(Solicitud).where(
        Solicitud.estado == EstadoSolicitud.VALIDADA,
        Solicitud.evaluador_id == None
    )
    pendientes = db.exec(statement).all()
    
    if not pendientes:
        return {
            "mensaje": "No hay solicitudes pendientes de asignación",
            "asignadas": 0
        }
    
    total_evaluadores = len(evaluadores)
    asignadas = 0
    
    # Algoritmo Round-Robin simple
    for i, sol in enumerate(pendientes):
        # Elige al evaluador usando módulo (distribución cíclica)
        evaluador_asignado = evaluadores[i % total_evaluadores]
        sol.evaluador_id = evaluador_asignado
        
        # Registrar en historial
        historial = HistorialEstado(
            solicitud_id=sol.id,
            estado_anterior=EstadoSolicitud.VALIDADA.value,
            estado_nuevo=EstadoSolicitud.VALIDADA.value,  # No cambia estado
            responsable="SISTEMA_ASIGNACION",
            comentario=f"Asignada automáticamente a {evaluador_asignado}"
        )
        
        db.add(sol)
        db.add(historial)
        asignadas += 1
    
    db.commit()
    
    return {
        "mensaje": f"Asignación completada exitosamente",
        "total_asignadas": asignadas,
        "distribucion": f"{asignadas} solicitudes repartidas entre {total_evaluadores} evaluadores",
        "promedio_por_evaluador": round(asignadas / total_evaluadores, 1)
    }


# ============================================================
# ENDPOINT 2: OBTENER CARGA DE TRABAJO DEL EVALUADOR
# ============================================================

@router.get("/mis-pendientes/{evaluador_id}")
def obtener_mis_pendientes(evaluador_id: str, db: Session = Depends(get_db)):
    """
    Obtiene las solicitudes asignadas a un evaluador específico.
    Incluye filtro por estado (solo VALIDADA por defecto).
    """
    statement = select(Solicitud).where(
        Solicitud.evaluador_id == evaluador_id,
        Solicitud.estado == EstadoSolicitud.VALIDADA
    )
    mis_tareas = db.exec(statement).all()
    
    # Separar por prioridad
    alta_prioridad = [s for s in mis_tareas if not s.requiere_consenso and s.match_score >= 70]
    consenso = [s for s in mis_tareas if s.requiere_consenso]
    baja_prioridad = [s for s in mis_tareas if not s.requiere_consenso and s.match_score < 70]
    
    return {
        "evaluador_id": evaluador_id,
        "total_pendientes": len(mis_tareas),
        "por_prioridad": {
            "alta": len(alta_prioridad),  # Score >= 70, no requiere consenso
            "consenso": len(consenso),    # Requiere evaluación por pares
            "baja": len(baja_prioridad)   # Score < 70
        },
        "solicitudes": {
            "alta_prioridad": alta_prioridad,
            "requieren_consenso": consenso,
            "baja_prioridad": baja_prioridad
        }
    }


# ============================================================
# ENDPOINT 3: DICTAMINAR SOLICITUD (APROBAR/RECHAZAR)
# ============================================================

@router.post("/dictaminar")
def dictaminar_solicitud(dictamen: DictamenRequest, db: Session = Depends(get_db)):
    """
    El evaluador humano toma la decisión final basada en la sugerencia de la IA.
    
    Validaciones:
    - Solo solicitudes en estado VALIDADA pueden ser dictaminadas
    - Estados válidos: APROBADA o NO_CUMPLE_PERFIL
    - Comentarios obligatorios si se rechaza
    """
    # Buscar solicitud
    sol = db.get(Solicitud, dictamen.solicitud_id)
    if not sol:
        raise HTTPException(status_code=404, detail="Solicitud no encontrada")
    
    # ===== VALIDACIONES DE NEGOCIO =====
    
    # Validación 1: Solo VALIDADA puede ser dictaminada
    if sol.estado != EstadoSolicitud.VALIDADA:
        raise HTTPException(
            status_code=400,
            detail=f"Solo se pueden dictaminar solicitudes en estado VALIDADA. Estado actual: {sol.estado.value}"
        )
    
    # Validación 2: Estados válidos de destino
    estados_validos = [EstadoSolicitud.APROBADA.value, EstadoSolicitud.NO_CUMPLE_PERFIL.value]
    if dictamen.nuevo_estado not in estados_validos:
        raise HTTPException(
            status_code=400,
            detail=f"Estado inválido. Use: {', '.join(estados_validos)}"
        )
    
    # Validación 3: Comentarios obligatorios si se rechaza
    if dictamen.nuevo_estado == EstadoSolicitud.NO_CUMPLE_PERFIL.value and not dictamen.comentarios.strip():
        raise HTTPException(
            status_code=400,
            detail="Debe proporcionar comentarios al rechazar una solicitud"
        )
    
    # Validación 4: Verificar que el evaluador tiene asignada la solicitud (opcional)
    # if sol.evaluador_id and sol.evaluador_id != "id_del_usuario_actual":
    #     raise HTTPException(403, "Esta solicitud está asignada a otro evaluador")
    
    # ===== APLICAR CAMBIOS =====
    
    estado_anterior = sol.estado
    sol.estado = EstadoSolicitud(dictamen.nuevo_estado)  # Convertir a Enum
    sol.comentarios_evaluador = dictamen.comentarios
    sol.requiere_consenso = False  # Ya fue evaluada, no requiere más consenso
    
    # ===== REGISTRAR EN HISTORIAL =====
    
    historial = HistorialEstado(
        solicitud_id=sol.id,
        estado_anterior=estado_anterior.value,
        estado_nuevo=dictamen.nuevo_estado,
        responsable=sol.evaluador_id or "EVALUADOR_MANUAL",
        comentario=dictamen.comentarios
    )
    
    db.add(historial)
    db.add(sol)
    db.commit()
    
    # ===== RESPUESTA =====
    
    return {
        "mensaje": f"Solicitud dictaminada exitosamente",
        "solicitud_id": sol.id,
        "curp": sol.curp,
        "estado_anterior": estado_anterior.value,
        "estado_nuevo": sol.estado.value,
        "score_ia": sol.match_score,
        "razon_ia": sol.razon_ia,
        "decision_evaluador": dictamen.nuevo_estado
    }


# ============================================================
# ENDPOINT 4: SELECCIÓN FINAL (TOP 10 POR CURSO)
# ============================================================

@router.post("/seleccion-final/{apoyo_id}")
def ejecutar_seleccion_final(apoyo_id: str, db: Session = Depends(get_db)):
    """
    Selecciona los mejores candidatos APROBADOS para un curso específico.
    """
    # Verificar que el curso existe
    apoyo = db.get(Apoyo, apoyo_id)
    if not apoyo:
        raise HTTPException(404, f"Curso con ID '{apoyo_id}' no encontrado")
    
    # ✅ VALIDACIÓN: Verificar si ya hay seleccionados
    statement_ya_seleccionados = select(Solicitud).where(
        Solicitud.apoyo_id == apoyo_id,
        Solicitud.estado == EstadoSolicitud.SELECCIONADA
    )
    ya_seleccionados = db.exec(statement_ya_seleccionados).all()
    
    if len(ya_seleccionados) > 0:
        return {
            "mensaje": f"⚠️ Este curso ya tiene {len(ya_seleccionados)} candidatos seleccionados",
            "curso_nombre": apoyo.nombre,
            "ya_seleccionados": len(ya_seleccionados),
            "capacidad_maxima": apoyo.capacidad,
            "lugares_disponibles": apoyo.capacidad - len(ya_seleccionados),
            "advertencia": "Si continúas, se seleccionarán MÁS candidatos (puede exceder capacidad)"
        }
    
    # Buscar todas las solicitudes APROBADAS para este curso
    statement = select(Solicitud).where(
        Solicitud.apoyo_id == apoyo_id,
        Solicitud.estado == EstadoSolicitud.APROBADA
    )
    candidatos = db.exec(statement).all()
    
    if not candidatos:
        return {
            "mensaje": f"No hay candidatos APROBADOS para el curso '{apoyo.nombre}'",
            "seleccionados": 0
        }
    
    # ✅ CALCULAR: Lugares disponibles
    lugares_disponibles = apoyo.capacidad - len(ya_seleccionados)
    
    if lugares_disponibles <= 0:
        raise HTTPException(
            400, 
            f"El curso '{apoyo.nombre}' ya alcanzó su capacidad máxima de {apoyo.capacidad} lugares"
        )
    
    # Ordenar por score descendente (mejores primero)
    candidatos_ordenados = sorted(candidatos, key=lambda x: x.match_score, reverse=True)
    
    # ✅ TOMAR SOLO LOS LUGARES DISPONIBLES (no toda la capacidad)
    seleccionados = candidatos_ordenados[:lugares_disponibles]
    
    # Cambiar estado a SELECCIONADA
    for sol in seleccionados:
        estado_anterior = sol.estado
        sol.estado = EstadoSolicitud.SELECCIONADA
        
        # Registrar en historial
        historial = HistorialEstado(
            solicitud_id=sol.id,
            estado_anterior=estado_anterior.value,
            estado_nuevo=EstadoSolicitud.SELECCIONADA.value,
            responsable="SISTEMA_SELECCION",
            comentario=f"Seleccionado en Top {apoyo.capacidad}. Score: {sol.match_score}"
        )
        
        db.add(sol)
        db.add(historial)
    
    db.commit()
    
    # Info de los seleccionados
    lista_seleccionados = [
        {
            "posicion": i + 1,
            "curp": s.curp,
            "nombre": f"{s.nombre} {s.primerApellido}",
            "score": s.match_score
        }
        for i, s in enumerate(seleccionados)
    ]
    
    # ✅ CALCULAR lugares restantes DESPUÉS de la selección
    lugares_restantes = apoyo.capacidad - (len(ya_seleccionados) + len(seleccionados))
    
    return {
        "mensaje": f"Proceso de selección completado para '{apoyo.nombre}'",
        "curso_id": apoyo_id,
        "curso_nombre": apoyo.nombre,
        "capacidad_maxima": apoyo.capacidad,
        "ya_seleccionados_antes": len(ya_seleccionados),
        "nuevos_seleccionados": len(seleccionados),
        "total_seleccionados_ahora": len(ya_seleccionados) + len(seleccionados),
        "lugares_restantes": lugares_restantes,
        "estado_inscripcion": "CERRADO" if lugares_restantes <= 0 else "ABIERTO",
        "total_candidatos_aprobados": len(candidatos),
        "score_corte": seleccionados[-1].match_score if seleccionados else 0,
        "lista_seleccionados": lista_seleccionados
    }



# ============================================================
# ENDPOINT 5: LISTAR SOLICITUDES CON FILTROS AVANZADOS
# ============================================================

@router.get("/solicitudes")
def listar_solicitudes(
    estado: Optional[str] = None,
    apoyo_id: Optional[str] = None,
    evaluador_id: Optional[str] = None,
    requiere_consenso: Optional[bool] = None,
    min_score: Optional[float] = None,
    max_score: Optional[float] = None,
    buscar: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
    db: Session = Depends(get_db)
):
    """
    Lista TODAS las solicitudes del sistema con formato completo.
    
    Retorna solicitudes con información detallada del curso asociado.
    """
    # Construir query base
    statement = select(Solicitud)
    
    # ===== APLICAR FILTROS =====
    
    if estado:
        try:
            estado_enum = EstadoSolicitud(estado)
            statement = statement.where(Solicitud.estado == estado_enum)
        except ValueError:
            raise HTTPException(400, f"Estado inválido: {estado}")
    
    if apoyo_id:
        statement = statement.where(Solicitud.apoyo_id == apoyo_id)
    
    if evaluador_id:
        statement = statement.where(Solicitud.evaluador_id == evaluador_id)
    
    if requiere_consenso is not None:
        statement = statement.where(Solicitud.requiere_consenso == requiere_consenso)
    
    if min_score is not None:
        statement = statement.where(Solicitud.match_score >= min_score)
    
    if max_score is not None:
        statement = statement.where(Solicitud.match_score <= max_score)
    
    if buscar:
        buscar_like = f"%{buscar}%"
        statement = statement.where(
            (Solicitud.nombre.like(buscar_like)) |  # type: ignore
            (Solicitud.primerApellido.like(buscar_like)) |  # type: ignore
            (Solicitud.curp.like(buscar_like))  # type: ignore
        )
    
    # Ordenar por fecha de creación
    statement = statement.order_by(Solicitud.created_at.desc())  # type: ignore
    
    # Contar total
    total_statement = statement
    total = len(db.exec(total_statement).all())
    
    # Aplicar paginación
    statement = statement.limit(limit).offset(offset)
    
    # Ejecutar query
    solicitudes = db.exec(statement).all()
    
    # ===== FORMATEAR RESPUESTA CON TODA LA INFO DEL CURSO =====
    
    resultado = []
    for sol in solicitudes:
        # Construir objeto del curso completo
        curso_info = None
        if sol.apoyo_obj:
            curso_info = {
                "id": sol.apoyo_obj.id,
                "nombre": sol.apoyo_obj.nombre,
                "desc": sol.apoyo_obj.desc,
                "prerrequisitos": sol.apoyo_obj.prerrequisitos,
                "keywords": sol.apoyo_obj.keywords,
                "tipo": sol.apoyo_obj.tipo,
                "capacidad": sol.apoyo_obj.capacidad,
                "created_at": sol.apoyo_obj.created_at.isoformat() if sol.apoyo_obj.created_at else None
            }
        
        # Construir objeto de la solicitud
        item = {
            "id": sol.id,
            "curp": sol.curp,
            "nombre_completo": f"{sol.nombre} {sol.primerApellido} {sol.segundoApellido or ''}".strip(),
            "nombre": sol.nombre,
            "primer_apellido": sol.primerApellido,
            "segundo_apellido": sol.segundoApellido,
            "genero": sol.genero,
            "estado": sol.estado.value,
            
            # ✅ INFO COMPLETA DEL CURSO
            "curso": curso_info,
            
            # Perfil del aspirante
            "perfil_aspirante": {
                "desc": sol.desc,
                "keywords": sol.keywords
            },
            
            # Documentos
            "documentos": {
                "ine_url": sol.ineUrl,
                "cv_url": sol.cvUrl
            },
            
            # Datos de evaluación
            "evaluacion": {
                "match_score": sol.match_score,
                "razon_ia": sol.razon_ia,
                "validacion_automatica": bool(sol.validacion_automatica),
                "requiere_consenso": sol.requiere_consenso,
                "evaluador_asignado": sol.evaluador_id,
                "comentarios_evaluador": sol.comentarios_evaluador
            },
            
            # Detalles de IA (parseados)
            "detalles_ia": json.loads(sol.detalles_ia) if sol.detalles_ia else None,
            
            # Metadata
            "fecha_creacion": sol.created_at.isoformat() if sol.created_at else None,
            "fecha_actualizacion": sol.updated_at.isoformat() if sol.updated_at else None
        }
        
        resultado.append(item)
    
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "pagina_actual": (offset // limit) + 1,
        "total_paginas": (total + limit - 1) // limit,
        "filtros_aplicados": {
            "estado": estado or "TODOS",
            "apoyo_id": apoyo_id,
            "evaluador_id": evaluador_id,
            "requiere_consenso": requiere_consenso,
            "rango_score": f"{min_score or 0}-{max_score or 100}",
            "buscar": buscar
        },
        "solicitudes": resultado
    }


# ============================================================
# ENDPOINT 6: OBTENER HISTORIAL DE UNA SOLICITUD
# ============================================================

@router.get("/solicitud/{solicitud_id}/historial")
def obtener_historial(solicitud_id: str, db: Session = Depends(get_db)):
    """
    Obtiene el historial completo de cambios de estado de una solicitud.
    Útil para auditoría y trazabilidad.
    """
    # Verificar que la solicitud existe
    sol = db.get(Solicitud, solicitud_id)
    if not sol:
        raise HTTPException(404, "Solicitud no encontrada")
    
    # Obtener historial ordenado por fecha (más reciente primero)
    statement = select(HistorialEstado).where(
        HistorialEstado.solicitud_id == solicitud_id
    ).order_by(HistorialEstado.timestamp.desc())  # type: ignore
    
    historial = db.exec(statement).all()
    
    return {
        "solicitud_id": solicitud_id,
        "curp": sol.curp,
        "nombre": f"{sol.nombre} {sol.primerApellido}",
        "estado_actual": sol.estado.value,
        "total_cambios": len(historial),
        "historial": historial
    }


# ============================================================
# ENDPOINT 7: LISTAR TODOS LOS APOYOS (CURSOS)
# ============================================================

@router.get("/apoyos")
def listar_apoyos(db: Session = Depends(get_db)):
    """
    Lista todos los cursos/certificaciones disponibles con lugares disponibles.
    """
    statement = select(Apoyo)
    apoyos = db.exec(statement).all()
    
    # ✅ AGREGAR: Calcular lugares disponibles para cada curso
    resultado = []
    for apoyo in apoyos:
        # Contar cuántos están seleccionados en este curso
        statement_seleccionados = select(Solicitud).where(
            Solicitud.apoyo_id == apoyo.id,
            Solicitud.estado == EstadoSolicitud.SELECCIONADA
        )
        seleccionados = len(db.exec(statement_seleccionados).all())
        
        # Calcular lugares disponibles
        lugares_disponibles = apoyo.capacidad - seleccionados
        
        resultado.append({
            "id": apoyo.id,
            "nombre": apoyo.nombre,
            "desc": apoyo.desc,
            "prerrequisitos": apoyo.prerrequisitos,
            "keywords": apoyo.keywords,
            "tipo": apoyo.tipo,
            "capacidad_maxima": apoyo.capacidad,  # ✅ Siempre 10
            "capacidad_actual": lugares_disponibles,  # ✅ NUEVO
            "lugares_disponibles": lugares_disponibles,  # ✅ Alias
            "seleccionados": seleccionados,
            "estado_inscripcion": "CERRADO" if lugares_disponibles <= 0 else "ABIERTO",
            "created_at": apoyo.created_at.isoformat() if apoyo.created_at else None
        })
    
    return {
        "total": len(resultado),
        "apoyos": resultado
    }


# ============================================================
# ENDPOINT 8: OBTENER DETALLE DE UN APOYO
# ============================================================

@router.get("/apoyos/{apoyo_id}")
def obtener_apoyo(apoyo_id: str, db: Session = Depends(get_db)):
    """
    Obtiene detalles de un curso específico.
    """
    apoyo = db.get(Apoyo, apoyo_id)
    if not apoyo:
        raise HTTPException(404, "Apoyo no encontrado")
    
    return apoyo


# ============================================================
# ENDPOINT 9: ESTADÍSTICAS DE UN CURSO ESPECÍFICO
# ============================================================

@router.get("/apoyos/{apoyo_id}/estadisticas")
def estadisticas_apoyo(apoyo_id: str, db: Session = Depends(get_db)):
    """
    Obtiene estadísticas completas de un curso.
    """
    apoyo = db.get(Apoyo, apoyo_id)
    if not apoyo:
        raise HTTPException(404, "Apoyo no encontrado")
    
    # Obtener todas las solicitudes del curso
    statement = select(Solicitud).where(Solicitud.apoyo_id == apoyo_id)
    todas = db.exec(statement).all()
    
    # Contar por estado
    por_estado = {}
    for estado in EstadoSolicitud:
        count = len([s for s in todas if s.estado == estado])
        por_estado[estado.value] = count
    
    # Calcular score promedio
    scores = [s.match_score for s in todas if s.match_score > 0]
    score_promedio = round(sum(scores) / len(scores), 2) if scores else 0
    
    # ✅ AGREGAR: Lugares disponibles
    seleccionados = por_estado.get(EstadoSolicitud.SELECCIONADA.value, 0)
    lugares_disponibles = apoyo.capacidad - seleccionados
    
    return {
        "apoyo_id": apoyo_id,
        "nombre_curso": apoyo.nombre,
        "capacidad_maxima": apoyo.capacidad,  # ✅ Siempre 10
        "capacidad_actual": lugares_disponibles,  # ✅ NUEVO: Lugares que quedan
        "total_solicitudes": len(todas),
        "por_estado": por_estado,
        "score_promedio": score_promedio,
        "seleccionados": seleccionados,
        "lugares_disponibles": lugares_disponibles,  # ✅ Repetido para claridad
        "estado_inscripcion": "CERRADO" if lugares_disponibles <= 0 else "ABIERTO"
    }

# app/routers/evaluacion.py (agregar este endpoint)

