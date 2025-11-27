# app/routers/dashboard.py

from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from sqlmodel import Session, select
from app.database import get_db
from app.services.ai_service import analizar_solicitud_individual
from app.models import Solicitud, Apoyo, HistorialEstado, EstadoSolicitud
from typing import Dict, List
from datetime import datetime
from collections import Counter
import json

router = APIRouter(prefix="/api/dashboard", tags=["Dashboard"])

# ============================================
# ESTADO GLOBAL PARA TRACKING DE PROCESAMIENTO ASÍNCRONO
# ============================================
procesamiento_estado = {
    "en_proceso": False,
    "total": 0,
    "procesadas": 0,
    "inicio": None,
    "ultima_actualizacion": None
}

# ============================================
# FUNCIÓN ASÍNCRONA DE PROCESAMIENTO
# ============================================
def procesar_solicitudes_en_background(db: Session):
    """
    Procesa solicitudes ENVIADA de forma asíncrona.
    Cada solicitud se actualiza inmediatamente después de ser procesada.
    """
    global procesamiento_estado
    
    try:
        # Marcar como en proceso
        procesamiento_estado["en_proceso"] = True
        procesamiento_estado["inicio"] = datetime.utcnow().isoformat()
        
        # Obtener solicitudes ENVIADA
        statement = select(Solicitud).where(Solicitud.estado == EstadoSolicitud.ENVIADA)
        pendientes = db.exec(statement).all()
        
        procesamiento_estado["total"] = len(pendientes)
        procesamiento_estado["procesadas"] = 0
        
        print(f"\n🤖 ===== INICIANDO PROCESAMIENTO ASÍNCRONO =====")
        print(f"📊 Total de solicitudes: {len(pendientes)}")
        print(f"⏰ Inicio: {procesamiento_estado['inicio']}\n")
        
        # Procesar cada solicitud individualmente
        for i, solicitud in enumerate(pendientes, 1):
            try:
                print(f"[{i}/{len(pendientes)}] 🔄 Procesando: {solicitud.curp} - {solicitud.nombre}")
                
                # ✅ LLAMADA A LA IA (solo pasamos el objeto solicitud)
                resultado = analizar_solicitud_individual(solicitud)
                
                # ===== ACTUALIZAR SOLICITUD =====
                solicitud.match_score = resultado["match_score"]
                solicitud.razon_ia = resultado["razon"]
                solicitud.detalles_ia = json.dumps(resultado["detalles"], ensure_ascii=False)
                solicitud.validacion_automatica = 1
                solicitud.requiere_consenso = resultado["requiere_consenso"]
                
                # Cambiar estado a VALIDADA
                estado_anterior = solicitud.estado
                solicitud.estado = EstadoSolicitud.VALIDADA
                
                # ===== REGISTRAR EN HISTORIAL =====
                historial = HistorialEstado(
                    solicitud_id=solicitud.id,
                    estado_anterior=estado_anterior.value,
                    estado_nuevo=EstadoSolicitud.VALIDADA.value,
                    responsable="IA_AUTOMATICA",
                    comentario=f"Análisis automático completado. Score: {resultado['match_score']}"
                )
                
                db.add(solicitud)
                db.add(historial)
                
                # ✅ COMMIT INDIVIDUAL
                db.commit()
                
                # Actualizar contador global
                procesamiento_estado["procesadas"] += 1
                procesamiento_estado["ultima_actualizacion"] = datetime.utcnow().isoformat()
                
                print(f"[{i}/{len(pendientes)}] ✅ Completado: Score {resultado['match_score']}")
                print(f"                      📊 Progreso: {procesamiento_estado['procesadas']}/{procesamiento_estado['total']}\n")
                
            except Exception as e:
                print(f"[{i}/{len(pendientes)}] ❌ Error procesando {solicitud.curp}: {str(e)}")
                db.rollback()
                continue
        
        print(f"\n🎉 ===== PROCESAMIENTO COMPLETADO =====")
        print(f"✅ Total procesadas: {procesamiento_estado['procesadas']}/{procesamiento_estado['total']}")
        
    except Exception as e:
        print(f"❌ Error general en procesamiento: {str(e)}")
        db.rollback()
    
    finally:
        # Marcar como finalizado
        procesamiento_estado["en_proceso"] = False

# ============================================================
# ENDPOINT 1: EJECUTAR IA (VERSIÓN ASÍNCRONA)
# ============================================================
@router.post("/ejecutar-ia")
async def ejecutar_ia_asincrono(
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db)
):
    """
    Inicia el procesamiento de IA en background (asíncrono).
    Retorna inmediatamente con código 202 (Accepted).
    
    Ventajas:
    - No bloquea el frontend
    - Actualizaciones en tiempo real
    - Cada solicitud se procesa y guarda individualmente
    - Permite navegar mientras procesa
    
    El frontend debe hacer polling a:
    - GET /api/dashboard/estado-procesamiento (para ver progreso)
    - GET /api/evaluacion/solicitudes (para ver solicitudes actualizadas)
    """
    global procesamiento_estado
    
    # Validar que no haya otro proceso en curso
    if procesamiento_estado["en_proceso"]:
        return {
            "mensaje": "⚠️ Ya hay un procesamiento en curso",
            "en_proceso": True,
            "progreso": {
                "procesadas": procesamiento_estado["procesadas"],
                "total": procesamiento_estado["total"],
                "porcentaje": round(
                    (procesamiento_estado["procesadas"] / procesamiento_estado["total"]) * 100, 1
                ) if procesamiento_estado["total"] > 0 else 0
            }
        }
    
    # Contar solicitudes ENVIADA
    statement = select(Solicitud).where(Solicitud.estado == EstadoSolicitud.ENVIADA)
    pendientes = db.exec(statement).all()
    
    if not pendientes:
        return {
            "mensaje": "No hay solicitudes en estado ENVIADA para procesar",
            "total": 0
        }
    
    # ✅ AGREGAR TAREA EN BACKGROUND
    background_tasks.add_task(procesar_solicitudes_en_background, db)
    
    return {
        "mensaje": "🚀 Procesamiento iniciado en background",
        "status": "PROCESSING",
        "total_a_procesar": len(pendientes),
        "en_proceso": True,
        "instrucciones": "El dashboard se actualizará automáticamente. Consulta GET /api/dashboard/estado-procesamiento para ver el progreso."
    }

# ============================================================
# ENDPOINT 2: ESTADO DEL PROCESAMIENTO
# ============================================================
@router.get("/estado-procesamiento")
def obtener_estado_procesamiento():
    """
    Retorna el estado actual del procesamiento asíncrono.
    Útil para mostrar una barra de progreso en tiempo real.
    
    Retorna:
    - en_proceso: bool (si está procesando actualmente)
    - total: int (total de solicitudes a procesar)
    - procesadas: int (solicitudes ya procesadas)
    - pendientes: int (solicitudes restantes)
    - porcentaje: float (progreso en %)
    - inicio: timestamp (cuándo empezó)
    - ultima_actualizacion: timestamp (última vez que se procesó una solicitud)
    """
    global procesamiento_estado
    
    porcentaje = 0
    if procesamiento_estado["total"] > 0:
        porcentaje = round(
            (procesamiento_estado["procesadas"] / procesamiento_estado["total"]) * 100, 1
        )
    
    return {
        "en_proceso": procesamiento_estado["en_proceso"],
        "total": procesamiento_estado["total"],
        "procesadas": procesamiento_estado["procesadas"],
        "pendientes": procesamiento_estado["total"] - procesamiento_estado["procesadas"],
        "porcentaje": porcentaje,
        "inicio": procesamiento_estado["inicio"],
        "ultima_actualizacion": procesamiento_estado["ultima_actualizacion"]
    }

# ============================================================
# ENDPOINT 3: ESTADÍSTICAS GENERALES DEL SISTEMA
# ============================================================
@router.get("/estadisticas")
def obtener_estadisticas(db: Session = Depends(get_db)):
    """
    Obtiene estadísticas generales completas del sistema.
    
    Incluye:
    - Total de solicitudes por estado
    - Métricas de automatización con IA
    - Indicadores de eficiencia
    - Score promedio
    - Tiempo ahorrado estimado
    """
    # Obtener todas las solicitudes
    todas = db.exec(select(Solicitud)).all()
    total = len(todas)
    
    if total == 0:
        return {
            "total_solicitudes": 0,
            "mensaje": "No hay solicitudes en el sistema. Ejecute la sincronización primero."
        }
    
    # ===== CONTAR POR ESTADO =====
    por_estado: Dict[str, int] = {}
    for estado in EstadoSolicitud:
        count = len([s for s in todas if s.estado == estado])
        por_estado[estado.value] = count
    
    # ===== MÉTRICAS DE IA =====
    validadas_auto = len([s for s in todas if s.validacion_automatica == 1])
    candidatos_fuertes = len([s for s in todas if s.match_score >= 70])
    candidatos_medios = len([s for s in todas if 50 <= s.match_score < 70])
    candidatos_debiles = len([s for s in todas if 0 < s.match_score < 50])
    requieren_consenso = len([s for s in todas if s.requiere_consenso])
    
    # ===== SCORE PROMEDIO =====
    scores = [s.match_score for s in todas if s.match_score > 0]
    score_promedio = round(sum(scores) / len(scores), 2) if scores else 0
    
    # ===== EFICIENCIA DE IA =====
    procesadas = len([s for s in todas if s.estado != EstadoSolicitud.EN_CAPTURA and s.estado != EstadoSolicitud.ENVIADA])
    eficiencia_ia = round((validadas_auto / procesadas * 100), 1) if procesadas > 0 else 0
    
    # ===== IMPACTO (TIEMPO AHORRADO) =====
    minutos_ahorrados = validadas_auto * 5
    horas_ahorradas = round(minutos_ahorrados / 60, 1)
    
    # ===== DISTRIBUCIÓN POR CURSOS =====
    apoyos = db.exec(select(Apoyo)).all()
    distribucion_cursos = []
    
    for apoyo in apoyos:
        solicitudes_curso = [s for s in todas if s.apoyo_id == apoyo.id]
        if solicitudes_curso:
            distribucion_cursos.append({
                "curso_id": apoyo.id,
                "curso_nombre": apoyo.nombre,
                "total_solicitudes": len(solicitudes_curso),
                "aprobadas": len([s for s in solicitudes_curso if s.estado == EstadoSolicitud.APROBADA]),
                "seleccionadas": len([s for s in solicitudes_curso if s.estado == EstadoSolicitud.SELECCIONADA]),
                "capacidad": apoyo.capacidad,
                "lugares_disponibles": apoyo.capacidad - len([s for s in solicitudes_curso if s.estado == EstadoSolicitud.SELECCIONADA])
            })
    
    # ===== RESPUESTA COMPLETA =====
    return {
        "resumen": {
            "total_solicitudes": total,
            "procesadas": procesadas,
            "pendientes": total - procesadas
        },
        "por_estado": por_estado,
        "metricas_ia": {
            "validaciones_automaticas": validadas_auto,
            "candidatos_fuertes": candidatos_fuertes,
            "candidatos_zona_media": candidatos_medios,
            "candidatos_debiles": candidatos_debiles,
            "requieren_consenso": requieren_consenso,
            "eficiencia_porcentaje": eficiencia_ia
        },
        "scores": {
            "promedio_general": score_promedio,
            "total_evaluados": len(scores),
            "distribucion": {
                "excelentes_90_100": len([s for s in scores if s >= 90]),
                "buenos_70_89": len([s for s in scores if 70 <= s < 90]),
                "medios_50_69": len([s for s in scores if 50 <= s < 70]),
                "bajos_0_49": len([s for s in scores if s < 50])
            }
        },
        "impacto": {
            "tiempo_ahorrado_minutos": minutos_ahorrados,
            "tiempo_ahorrado_horas": horas_ahorradas,
            "porcentaje_automatizado": eficiencia_ia,
            "equivalente_personal": f"Trabajo de {round(horas_ahorradas / 8, 1)} personas por día completo"
        },
        "distribucion_por_curso": distribucion_cursos
    }

# ============================================================
# ENDPOINT 4: ESTADÍSTICAS DE UN EVALUADOR ESPECÍFICO
# ============================================================
@router.get("/evaluador/{evaluador_id}/estadisticas")
def estadisticas_evaluador(evaluador_id: str, db: Session = Depends(get_db)):
    """
    Obtiene métricas de rendimiento de un evaluador específico.
    """
    statement = select(Solicitud).where(Solicitud.evaluador_id == evaluador_id)
    asignadas = db.exec(statement).all()
    
    if not asignadas:
        return {
            "evaluador_id": evaluador_id,
            "mensaje": "Este evaluador no tiene solicitudes asignadas",
            "total_asignadas": 0
        }
    
    total = len(asignadas)
    pendientes = [s for s in asignadas if s.estado == EstadoSolicitud.VALIDADA]
    completadas = [s for s in asignadas if s.estado in [EstadoSolicitud.APROBADA, EstadoSolicitud.NO_CUMPLE_PERFIL]]
    
    aprobadas = len([s for s in completadas if s.estado == EstadoSolicitud.APROBADA])
    rechazadas = len([s for s in completadas if s.estado == EstadoSolicitud.NO_CUMPLE_PERFIL])
    
    consenso_total = len([s for s in asignadas if s.requiere_consenso])
    consenso_resueltos = len([s for s in completadas if s.requiere_consenso])
    
    tasa_aprobacion = round((aprobadas / len(completadas) * 100), 1) if completadas else 0
    
    scores_aprobados = [s.match_score for s in completadas if s.estado == EstadoSolicitud.APROBADA]
    score_promedio_aprobados = round(sum(scores_aprobados) / len(scores_aprobados), 2) if scores_aprobados else 0
    
    return {
        "evaluador_id": evaluador_id,
        "carga_trabajo": {
            "total_asignadas": total,
            "pendientes": len(pendientes),
            "completadas": len(completadas),
            "porcentaje_completado": round((len(completadas) / total * 100), 1) if total > 0 else 0
        },
        "decisiones": {
            "aprobadas": aprobadas,
            "rechazadas": rechazadas,
            "tasa_aprobacion": tasa_aprobacion
        },
        "consenso": {
            "total_casos": consenso_total,
            "resueltos": consenso_resueltos,
            "pendientes": consenso_total - consenso_resueltos
        },
        "scores": {
            "promedio_aprobados": score_promedio_aprobados
        }
    }

# ============================================================
# ENDPOINT 5: RESUMEN EJECUTIVO
# ============================================================
@router.get("/resumen-ejecutivo")
def resumen_ejecutivo(db: Session = Depends(get_db)):
    """
    Genera un resumen ejecutivo optimizado para la presentación del Hackatón.
    """
    todas = db.exec(select(Solicitud)).all()
    total = len(todas)
    
    if total == 0:
        return {"mensaje": "No hay datos para generar resumen"}
    
    validadas_auto = len([s for s in todas if s.validacion_automatica == 1])
    aprobadas = len([s for s in todas if s.estado == EstadoSolicitud.APROBADA])
    seleccionadas = len([s for s in todas if s.estado == EstadoSolicitud.SELECCIONADA])
    consenso = len([s for s in todas if s.requiere_consenso])
    
    procesadas = len([s for s in todas if s.estado not in [EstadoSolicitud.EN_CAPTURA, EstadoSolicitud.ENVIADA]])
    eficiencia = round((validadas_auto / procesadas * 100), 1) if procesadas > 0 else 0
    
    minutos_manual = total * 5
    minutos_con_ia = (total - validadas_auto) * 5 + (validadas_auto * 0.5)
    ahorro_minutos = minutos_manual - minutos_con_ia
    ahorro_horas = round(ahorro_minutos / 60, 1)
    porcentaje_ahorro = round((ahorro_minutos / minutos_manual * 100), 1)
    
    precision_estimada = round(((validadas_auto - consenso) / validadas_auto * 100), 1) if validadas_auto > 0 else 0
    
    apoyos = db.exec(select(Apoyo)).all()
    cursos_stats = []
    for apoyo in apoyos:
        count = len([s for s in todas if s.apoyo_id == apoyo.id])
        if count > 0:
            cursos_stats.append({
                "nombre": apoyo.nombre,
                "solicitudes": count
            })
    cursos_stats.sort(key=lambda x: x["solicitudes"], reverse=True)
    
    return {
        "titulo": "🎯 Resumen Ejecutivo - Sistema de Evaluación con IA",
        "metricas_clave": {
            "total_solicitudes_procesadas": total,
            "automatizacion_lograda": f"{eficiencia}%",
            "tiempo_ahorrado": f"{ahorro_horas} horas ({porcentaje_ahorro}% reducción)",
            "precision_ia_estimada": f"{precision_estimada}%"
        },
        "resultados": {
            "validadas_automaticamente": validadas_auto,
            "aprobadas_para_seleccion": aprobadas,
            "seleccionadas_finales": seleccionadas,
            "requieren_revision_humana": consenso
        },
        "impacto_operativo": {
            "reduccion_carga_manual": f"{eficiencia}%",
            "equivalente_personal": f"Ahorro de {round(ahorro_horas / 8, 1)} días-persona",
            "velocidad_procesamiento": f"{round(total / (ahorro_horas or 1), 1)} solicitudes/hora con IA vs {round(total / (minutos_manual / 60), 1)} sin IA"
        },
        "top_3_cursos_mas_solicitados": cursos_stats[:3]
    }

# ============================================================
# ENDPOINT 6: ANÁLISIS DE IA DETALLADO
# ============================================================
@router.get("/analisis-ia-detallado")
def analisis_ia_detallado(db: Session = Depends(get_db)):
    """
    Análisis profundo de las evaluaciones realizadas por la IA.
    """
    solicitudes_evaluadas = db.exec(
        select(Solicitud).where(Solicitud.detalles_ia != None)
    ).all()
    
    if not solicitudes_evaluadas:
        return {
            "mensaje": "No hay solicitudes evaluadas por IA aún",
            "total": 0
        }
    
    todas_fortalezas = []
    todas_areas_mejora = []
    niveles = []
    recomendaciones = []
    
    for sol in solicitudes_evaluadas:
        if sol.detalles_ia:
            try:
                detalles = json.loads(sol.detalles_ia)
                
                if "fortalezas" in detalles and isinstance(detalles["fortalezas"], list):
                    todas_fortalezas.extend(detalles["fortalezas"])
                
                if "areas_mejora" in detalles and isinstance(detalles["areas_mejora"], list):
                    todas_areas_mejora.extend(detalles["areas_mejora"])
                
                if "nivel_estimado" in detalles:
                    niveles.append(detalles["nivel_estimado"])
                
                if "recomendacion_ia" in detalles:
                    recomendaciones.append(detalles["recomendacion_ia"])
                    
            except json.JSONDecodeError:
                continue
    
    fortalezas_top = Counter(todas_fortalezas).most_common(10)
    areas_mejora_top = Counter(todas_areas_mejora).most_common(10)
    niveles_dist = Counter(niveles)
    recomendaciones_dist = Counter(recomendaciones)
    
    return {
        "total_evaluadas": len(solicitudes_evaluadas),
        "fortalezas_mas_comunes": [
            {"fortaleza": f, "frecuencia": c} for f, c in fortalezas_top
        ],
        "areas_mejora_mas_frecuentes": [
            {"area": a, "frecuencia": c} for a, c in areas_mejora_top
        ],
        "distribucion_niveles": dict(niveles_dist),
        "distribucion_recomendaciones": dict(recomendaciones_dist),
        "insights": {
            "fortaleza_predominante": fortalezas_top[0][0] if fortalezas_top else "N/A",
            "brecha_mas_comun": areas_mejora_top[0][0] if areas_mejora_top else "N/A",
            "nivel_predominante": niveles_dist.most_common(1)[0][0] if niveles_dist else "N/A"
        }
    }

# ============================================================
# ENDPOINT 7: ACTIVIDAD RECIENTE
# ============================================================
@router.get("/actividad-reciente")
def actividad_reciente(limit: int = 20, db: Session = Depends(get_db)):
    """
    Muestra los cambios de estado más recientes en el sistema.
    """
    statement = select(HistorialEstado).order_by(
        HistorialEstado.timestamp.desc()  # type: ignore
    ).limit(limit)
    
    historial = db.exec(statement).all()
    
    actividades = []
    for h in historial:
        sol = db.get(Solicitud, h.solicitud_id)
        if sol:
            actividades.append({
                "timestamp": h.timestamp.isoformat(),
                "solicitud_curp": sol.curp,
                "nombre": f"{sol.nombre} {sol.primerApellido}",
                "cambio": f"{h.estado_anterior or 'N/A'} → {h.estado_nuevo}",
                "responsable": h.responsable,
                "comentario": h.comentario
            })
    
    return {
        "total_cambios_recientes": len(actividades),
        "actividades": actividades
    }
