# app/routers/dashboard.py

from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session, select
from app.database import get_db
from app.services.ai_service import procesar_solicitudes_inteligente
from app.models import Solicitud, Apoyo, HistorialEstado, EstadoSolicitud
from typing import Dict, List
import json

router = APIRouter(prefix="/api/dashboard", tags=["Dashboard"])


# ============================================================
# ENDPOINT 1: EJECUTAR ANÁLISIS DE IA
# ============================================================

@router.post("/ejecutar-ia")
def ejecutar_analisis_ia(db: Session = Depends(get_db)):
    """
    Ejecuta el análisis inteligente con IA sobre todas las solicitudes en estado ENVIADA.
    
    Este es el endpoint principal que:
    - Valida INE con visión multimodal
    - Evalúa CV contra perfil del curso
    - Calcula score de matching
    - Asigna estado VALIDADA automáticamente
    - Detecta casos que requieren consenso
    """
    resultado = procesar_solicitudes_inteligente(db)
    
    return {
        "mensaje": "Proceso de análisis con IA finalizado",
        "detalles": resultado,
        "tiempo_ahorrado_estimado": f"{round(resultado.get('validadas_auto', 0) * 5 / 60, 1)} horas",
        "eficiencia": f"{round(resultado.get('validadas_auto', 0) / max(resultado.get('procesadas', 1), 1) * 100, 1)}%"
    }


# ============================================================
# ENDPOINT 2: ESTADÍSTICAS GENERALES DEL SISTEMA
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
    # Suponemos 5 minutos por validación manual vs automática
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
            "candidatos_fuertes": candidatos_fuertes,  # Score >= 70
            "candidatos_zona_media": candidatos_medios,  # Score 50-69
            "candidatos_debiles": candidatos_debiles,  # Score < 50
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
# ENDPOINT 3: ESTADÍSTICAS DE UN EVALUADOR ESPECÍFICO
# ============================================================

@router.get("/evaluador/{evaluador_id}/estadisticas")
def estadisticas_evaluador(evaluador_id: str, db: Session = Depends(get_db)):
    """
    Obtiene métricas de rendimiento de un evaluador específico.
    
    Incluye:
    - Carga de trabajo total y pendiente
    - Decisiones tomadas (aprobadas/rechazadas)
    - Tasa de aprobación
    - Casos de consenso
    """
    # Solicitudes asignadas a este evaluador
    statement = select(Solicitud).where(Solicitud.evaluador_id == evaluador_id)
    asignadas = db.exec(statement).all()
    
    if not asignadas:
        return {
            "evaluador_id": evaluador_id,
            "mensaje": "Este evaluador no tiene solicitudes asignadas",
            "total_asignadas": 0
        }
    
    total = len(asignadas)
    
    # Separar por estado
    pendientes = [s for s in asignadas if s.estado == EstadoSolicitud.VALIDADA]
    completadas = [s for s in asignadas if s.estado in [EstadoSolicitud.APROBADA, EstadoSolicitud.NO_CUMPLE_PERFIL]]
    
    aprobadas = len([s for s in completadas if s.estado == EstadoSolicitud.APROBADA])
    rechazadas = len([s for s in completadas if s.estado == EstadoSolicitud.NO_CUMPLE_PERFIL])
    
    # Casos especiales
    consenso_total = len([s for s in asignadas if s.requiere_consenso])
    consenso_resueltos = len([s for s in completadas if s.requiere_consenso])
    
    # Tasa de aprobación
    tasa_aprobacion = round((aprobadas / len(completadas) * 100), 1) if completadas else 0
    
    # Scores de decisiones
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
# ENDPOINT 4: RESUMEN EJECUTIVO (PARA PRESENTACIÓN)
# ============================================================

@router.get("/resumen-ejecutivo")
def resumen_ejecutivo(db: Session = Depends(get_db)):
    """
    Genera un resumen ejecutivo optimizado para la presentación del Hackatón.
    
    Muestra las métricas más impactantes:
    - Eficiencia de automatización
    - Tiempo ahorrado
    - Precisión de la IA
    - ROI estimado
    """
    todas = db.exec(select(Solicitud)).all()
    total = len(todas)
    
    if total == 0:
        return {"mensaje": "No hay datos para generar resumen"}
    
    # Métricas clave
    validadas_auto = len([s for s in todas if s.validacion_automatica == 1])
    aprobadas = len([s for s in todas if s.estado == EstadoSolicitud.APROBADA])
    seleccionadas = len([s for s in todas if s.estado == EstadoSolicitud.SELECCIONADA])
    consenso = len([s for s in todas if s.requiere_consenso])
    
    # Eficiencia
    procesadas = len([s for s in todas if s.estado not in [EstadoSolicitud.EN_CAPTURA, EstadoSolicitud.ENVIADA]])
    eficiencia = round((validadas_auto / procesadas * 100), 1) if procesadas > 0 else 0
    
    # Tiempo ahorrado
    minutos_manual = total * 5  # 5 min por solicitud manual
    minutos_con_ia = (total - validadas_auto) * 5 + (validadas_auto * 0.5)  # IA toma 30 seg
    ahorro_minutos = minutos_manual - minutos_con_ia
    ahorro_horas = round(ahorro_minutos / 60, 1)
    porcentaje_ahorro = round((ahorro_minutos / minutos_manual * 100), 1)
    
    # Precisión de IA (consenso = zona gris, no errores)
    precision_estimada = round(((validadas_auto - consenso) / validadas_auto * 100), 1) if validadas_auto > 0 else 0
    
    # Cursos más solicitados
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
# ENDPOINT 5: ANÁLISIS DE DETALLES DE IA
# ============================================================

@router.get("/analisis-ia-detallado")
def analisis_ia_detallado(db: Session = Depends(get_db)):
    """
    Análisis profundo de las evaluaciones realizadas por la IA.
    
    Muestra:
    - Fortalezas más comunes encontradas
    - Áreas de mejora más frecuentes
    - Distribución de niveles (Junior/Mid/Senior)
    - Recomendaciones de la IA
    """
    solicitudes_evaluadas = db.exec(
        select(Solicitud).where(Solicitud.detalles_ia != None)
    ).all()
    
    if not solicitudes_evaluadas:
        return {
            "mensaje": "No hay solicitudes evaluadas por IA aún",
            "total": 0
        }
    
    # Extraer y analizar detalles de IA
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
    
    # Contar frecuencias
    from collections import Counter
    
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
# ENDPOINT 6: ACTIVIDAD RECIENTE DEL SISTEMA
# ============================================================

@router.get("/actividad-reciente")
def actividad_reciente(limit: int = 20, db: Session = Depends(get_db)):
    """
    Muestra los cambios de estado más recientes en el sistema.
    Útil para monitoreo en tiempo real durante la demo.
    """
    statement = select(HistorialEstado).order_by(
        HistorialEstado.timestamp.desc()  # type: ignore
    ).limit(limit)
    
    historial = db.exec(statement).all()
    
    actividades = []
    for h in historial:
        # Obtener info de la solicitud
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
