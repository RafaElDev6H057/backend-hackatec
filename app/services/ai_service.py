# app/services/ai_service.py

import os
import json
import time
import requests
import google.generativeai as genai  # type: ignore
from sqlmodel import Session, select
from dotenv import load_dotenv
from app.models import Solicitud, HistorialEstado, EstadoSolicitud

# ============================================================
# CONFIGURACIÓN DE GOOGLE GEMINI
# ============================================================
load_dotenv()

API_KEY = os.getenv("GEMINI_API_KEY")

if API_KEY:
    genai.configure(api_key=API_KEY)  # type: ignore
    print("✅ Conectado a Google Gemini AI.")
else:
    print("⚠️ ADVERTENCIA: No se encontró GEMINI_API_KEY en .env")

MODEL_NAME = "gemini-2.5-flash-lite"

try:
    model = genai.GenerativeModel(MODEL_NAME)  # type: ignore
    print(f"✅ Modelo cargado: {MODEL_NAME}")
except Exception as e:
    print(f"❌ Error al cargar modelo: {e}")
    model = None


# ============================================================
# FUNCIÓN: LIMPIAR RESPUESTA JSON DE GEMINI
# ============================================================
def limpiar_json_gemini(texto: str) -> str:
    """
    Limpia la respuesta de Gemini para extraer solo el JSON válido.
    Gemini a veces incluye markdown (``````) o texto adicional.
    """
    # Remover bloques de código markdown
    texto = texto.replace("``````", "").strip()
    
    # Si hay múltiples líneas, buscar el objeto JSON
    if "{" in texto and "}" in texto:
        inicio = texto.find("{")
        fin = texto.rfind("}") + 1
        return texto[inicio:fin]
    
    return texto


# ============================================================
# FUNCIÓN: DESCARGAR PDF A MEMORIA
# ============================================================
def descargar_bytes(url: str) -> bytes:
    """
    Descarga un archivo PDF desde una URL a memoria RAM.
    Timeout de 10 segundos para evitar bloqueos.
    """
    try:
        resp = requests.get(url, timeout=10)
        if resp.status_code == 200:
            return resp.content
    except Exception as e:
        print(f"⚠️ Error al descargar {url}: {e}")
    return None  # type: ignore


# ============================================================
# FUNCIÓN: ANALIZAR UNA SOLICITUD INDIVIDUAL
# ============================================================
def analizar_solicitud_individual(sol_data: dict, perfil_curso_str: str) -> dict:
    """
    Procesa UNA solicitud completa con IA multimodal.
    
    Retorna dict con:
    - validada: bool
    - ine_texto: str (CURP encontrada)
    - match_score: float (0-100)
    - razon_cv: str (feedback principal)
    - detalles: dict (JSON con info extendida)
    - error: str | None
    """
    resultado = {
        "validada": False,
        "ine_texto": "",
        "match_score": 0.0,
        "razon_cv": "",
        "detalles": {},  # ✅ NUEVO: Info extendida para guardar en DB
        "error": None
    }
    
    try:
        if not model:
            resultado["error"] = "Modelo IA no cargado. Verifica GEMINI_API_KEY en .env"
            return resultado
        
        # ============================================================
        # PASO 1: VALIDACIÓN DE INE CON IA (OCR + VERIFICACIÓN)
        # ============================================================
        bytes_ine = descargar_bytes(sol_data["ineUrl"])
        
        if not bytes_ine:
            resultado["error"] = "No se pudo descargar el PDF de INE"
            resultado["detalles"]["ine_descarga"] = "FALLO"
            return resultado
        
        resultado["detalles"]["ine_descarga"] = "OK"
        
        prompt_ine = f"""
Eres un validador de documentos oficiales mexicanos para un sistema de Hackatón/Pruebas.

**CONTEXTO IMPORTANTE:**
Este sistema está en fase de prueba y usa documentos ficticios generados para demostración.
Si encuentras marcas de agua como "GENERADO PARA FINES DE PRUEBA", "NO ES UNA INE REAL", 
"DOCUMENTO DE PRUEBA" o similares, IGNÓRALAS. Son datos de prueba válidos para este proyecto.

**TU TAREA:**
Analiza esta imagen de INE y verifica:
1. ¿Es un documento legible? (ignora marcas de agua de prueba)
2. ¿Contiene la CURP: '{sol_data["curp"]}'?
3. ¿Tiene la estructura visual correcta de una INE mexicana?

**RESPONDE ÚNICAMENTE CON JSON:**
{{
    "encontrada": boolean,
    "texto_leido": "CURP encontrada o vacío",
    "es_valida": boolean,
    "confianza": number (0-100),
    "observaciones": "comentario breve si hay problemas REALES"
}}

**CRITERIOS DE VALIDACIÓN:**
- Documento legible con texto claro
- CURP presente y coincide con la esperada
- Estructura visual de INE (foto, datos, etc.)
- IGNORAR: Marcas de agua de "prueba", "fake", "generado", etc.
- Rechazar solo si: ilegible, CURP incorrecta, o claramente corrupto
"""
        
        try:
            resp_ine = model.generate_content([
                {"mime_type": "application/pdf", "data": bytes_ine},
                prompt_ine
            ])
            
            # ✅ FIX: Limpiar respuesta antes de parsear JSON
            texto_limpio = limpiar_json_gemini(resp_ine.text)
            json_ine = json.loads(texto_limpio)
            
            # Guardar detalles de validación INE
            resultado["detalles"]["ine_confianza"] = json_ine.get("confianza", 0)
            resultado["detalles"]["ine_observaciones"] = json_ine.get("observaciones", "")
            
            # ✅ VALIDACIÓN: Requiere confianza >= 70% y documento válido
            if json_ine.get("es_valida") and json_ine.get("confianza", 0) >= 70:
                resultado["validada"] = True
                resultado["ine_texto"] = json_ine.get("texto_leido", "")
                print(f"  ✅ INE validada. Confianza: {json_ine.get('confianza')}%")
            else:
                resultado["error"] = f"INE rechazada. Confianza: {json_ine.get('confianza', 0)}%. {json_ine.get('observaciones', '')}"
                print(f"  ❌ INE rechazada: {resultado['error']}")
                
        except json.JSONDecodeError as e:
            resultado["error"] = f"INE: Error al parsear JSON de la IA: {e}"
            print(f"  ❌ {resultado['error']}")
            print(f"  📄 Respuesta raw de Gemini: {resp_ine.text[:200]}")
        except Exception as e:
            resultado["error"] = f"INE: Error en análisis: {e}"
            print(f"  ❌ {resultado['error']}")
        
        # ============================================================
        # PASO 2: EVALUACIÓN DE CV (Solo si INE fue validada)
        # ============================================================
        if resultado["validada"] and perfil_curso_str:
            bytes_cv = descargar_bytes(sol_data["cvUrl"])
            
            if not bytes_cv:
                resultado["error"] = "INE OK pero no se pudo descargar CV"
                resultado["detalles"]["cv_descarga"] = "FALLO"
                return resultado
            
            resultado["detalles"]["cv_descarga"] = "OK"
            
            prompt_cv = f"""
Eres un reclutador técnico experto evaluando candidatos para un curso.

**PERFIL DEL CURSO:**
{perfil_curso_str}

**TU TAREA:**
Analiza el CV adjunto y determina qué tan apto es el candidato para este curso.

**CRITERIOS DE EVALUACIÓN:**
1. **Habilidades técnicas:** ¿Tiene las tecnologías/herramientas mencionadas en los keywords del curso?
2. **Experiencia relevante:** ¿Ha trabajado en proyectos similares? ¿Cuántos años de experiencia?
3. **Formación académica:** ¿Cumple con los prerrequisitos educativos?
4. **Potencial de aprendizaje:** ¿Muestra motivación y capacidad de adaptación?

**CONSIDERACIONES:**
- Sé flexible con sinónimos (ej: "Python" = "programación en Python")
- Valora proyectos personales y freelance
- Un candidato junior motivado puede ser mejor que uno senior sin interés

**RESPONDE ÚNICAMENTE CON JSON:**
{{
    "score": number (0-100),
    "razon": "explicación de 2-3 líneas sobre tu decisión",
    "fortalezas": ["lista", "de", "3-5", "fortalezas"],
    "areas_mejora": ["lista", "de", "2-3", "áreas", "que", "le", "faltan"],
    "nivel_estimado": "Junior | Mid | Senior",
    "recomendacion": "APROBAR | REVISAR | RECHAZAR"
}}

**ESCALA DE SCORING:**
- 90-100: Candidato ideal, cumple todos los requisitos
- 70-89: Buen candidato, cumple mayoría de requisitos
- 50-69: Candidato límite, requiere revisión humana
- 30-49: No cumple varios requisitos importantes
- 0-29: No apto para el curso
"""
            
            try:
                resp_cv = model.generate_content([
                    {"mime_type": "application/pdf", "data": bytes_cv},
                    prompt_cv
                ])
                
                # ✅ FIX: Limpiar respuesta antes de parsear JSON
                texto_limpio_cv = limpiar_json_gemini(resp_cv.text)
                json_cv = json.loads(texto_limpio_cv)
                
                # Guardar resultados principales
                resultado["match_score"] = float(json_cv.get("score", 0))
                resultado["razon_cv"] = json_cv.get("razon", "Sin razón proporcionada")
                
                # ✅ NUEVO: Guardar detalles extendidos
                resultado["detalles"]["fortalezas"] = json_cv.get("fortalezas", [])
                resultado["detalles"]["areas_mejora"] = json_cv.get("areas_mejora", [])
                resultado["detalles"]["nivel_estimado"] = json_cv.get("nivel_estimado", "No especificado")
                resultado["detalles"]["recomendacion_ia"] = json_cv.get("recomendacion", "REVISAR")
                
                print(f"  📊 Score: {resultado['match_score']} | Recomendación: {json_cv.get('recomendacion')}")
                
            except json.JSONDecodeError as e:
                resultado["error"] = f"CV: Error al parsear JSON de la IA: {e}"
                print(f"  ❌ {resultado['error']}")
                print(f"  📄 Respuesta raw de Gemini: {resp_cv.text[:200]}")
            except Exception as e:
                resultado["error"] = f"CV: Error en análisis: {e}"
                print(f"  ❌ {resultado['error']}")
                
    except Exception as e:
        resultado["error"] = f"Error general en análisis: {str(e)}"
        print(f"  ❌ {resultado['error']}")
    
    return resultado


# ============================================================
# FUNCIÓN: PROCESAR TODAS LAS SOLICITUDES PENDIENTES
# ============================================================
def procesar_solicitudes_inteligente(db: Session):
    """
    Orquestador principal que procesa todas las solicitudes en estado ENVIADA.
    
    Características:
    - Procesamiento secuencial con rate limiting
    - Guarda detalles completos de IA en DB
    - Registra cambios de estado en historial de auditoría
    - Detecta casos que requieren consenso
    """
    
    # ===== PASO 1: OBTENER SOLICITUDES PENDIENTES =====
    statement = select(Solicitud).where(Solicitud.estado == EstadoSolicitud.ENVIADA)
    solicitudes = db.exec(statement).all()
    
    total = len(solicitudes)
    
    if total == 0:
        print("ℹ️ No hay solicitudes en estado ENVIADA para procesar.")
        return {"mensaje": "No hay solicitudes pendientes", "procesadas": 0}
    
    print("=" * 70)
    print(f"🚀 INICIANDO ANÁLISIS INTELIGENTE CON IA")
    print(f"📋 Total de solicitudes a procesar: {total}")
    print(f"⏳ Tiempo estimado: {total * 5} segundos (~{round(total * 5 / 60, 1)} minutos)")
    print("=" * 70)
    
    # Reporte de resultados
    reporte = {
        "procesadas": 0,
        "validadas_auto": 0,
        "aprobadas_sugeridas": 0,
        "requieren_consenso": 0,
        "rechazadas_auto": 0,
        "errores": 0
    }
    
    # ===== PASO 2: PROCESAR CADA SOLICITUD =====
    for i, sol in enumerate(solicitudes):
        print(f"\n🔹 [{i+1}/{total}] Analizando: {sol.curp} ({sol.nombre} {sol.primerApellido})")
        
        # Preparar contexto del curso
        perfil_curso = ""
        if sol.apoyo_obj:
            perfil_curso = f"""
CURSO: {sol.apoyo_obj.nombre}
KEYWORDS: {sol.apoyo_obj.keywords}
DESCRIPCIÓN: {sol.apoyo_obj.desc}
PRERREQUISITOS: {sol.apoyo_obj.prerrequisitos}
"""
        
        # Datos de la solicitud
        datos_sol = {
            "curp": sol.curp,
            "ineUrl": sol.ineUrl,
            "cvUrl": sol.cvUrl
        }
        
        # ===== LLAMADA A LA IA =====
        res = analizar_solicitud_individual(datos_sol, perfil_curso)
        
        # ===== PROCESAR RESULTADOS =====
        estado_anterior = sol.estado
        
        if res["error"]:
            # Hubo un error en el análisis
            print(f"  ❌ Error: {res['error']}")
            reporte["errores"] += 1
            
            # Registrar en historial
            historial = HistorialEstado(
                solicitud_id=sol.id,
                estado_anterior=estado_anterior.value,
                estado_nuevo=estado_anterior.value,  # No cambió
                responsable="IA_AUTOMATICA",
                comentario=f"Error en análisis: {res['error']}"
            )
            db.add(historial)
            
        elif res["validada"]:
            # ✅ INE validada, cambiar estado a VALIDADA
            sol.estado = EstadoSolicitud.VALIDADA
            sol.validacion_automatica = 1
            sol.match_score = res["match_score"]
            sol.razon_ia = res["razon_cv"]
            
            # ✅ NUEVO: Guardar detalles completos como JSON
            sol.detalles_ia = json.dumps(res["detalles"], ensure_ascii=False)
            
            # Determinar si requiere consenso (zona gris 50-69)
            if 50 <= sol.match_score <= 69:
                sol.requiere_consenso = True
                print(f"  ⚖️ Requiere Consenso | Score: {sol.match_score} | {res['detalles'].get('recomendacion_ia', 'REVISAR')}")
                reporte["requieren_consenso"] += 1
            elif sol.match_score >= 70:
                sol.requiere_consenso = False
                print(f"  ✅ Aprobación Sugerida | Score: {sol.match_score} | {res['detalles'].get('recomendacion_ia', 'APROBAR')}")
                reporte["aprobadas_sugeridas"] += 1
            else:
                sol.requiere_consenso = False
                print(f"  ⚠️ Score Bajo | Score: {sol.match_score} | {res['detalles'].get('recomendacion_ia', 'RECHAZAR')}")
                reporte["rechazadas_auto"] += 1
            
            reporte["validadas_auto"] += 1
            
            # Registrar cambio de estado en historial
            historial = HistorialEstado(
                solicitud_id=sol.id,
                estado_anterior=estado_anterior.value,
                estado_nuevo=EstadoSolicitud.VALIDADA.value,
                responsable="IA_AUTOMATICA",
                comentario=f"Validación automática exitosa. Score: {sol.match_score}/100. {res['razon_cv']}"
            )
            db.add(historial)
            
        else:
            # INE rechazada
            print(f"  ❌ INE Rechazada por IA")
            reporte["errores"] += 1
            
            # Registrar en historial (sin cambiar estado)
            historial = HistorialEstado(
                solicitud_id=sol.id,
                estado_anterior=estado_anterior.value,
                estado_nuevo=estado_anterior.value,
                responsable="IA_AUTOMATICA",
                comentario=f"INE rechazada. {res.get('error', 'Documento no válido')}"
            )
            db.add(historial)
        
        # Guardar cambios en DB (commit por cada solicitud para seguridad)
        db.add(sol)
        db.commit()
        reporte["procesadas"] += 1
        
        # ===== RATE LIMITER (FRENO DE MANO) =====
        # Pausa entre requests para no saturar API gratuita de Gemini
        if i < total - 1:
            tiempo_espera = 5  # Ajusta si es necesario (5-10 segundos)
            time.sleep(tiempo_espera)
    
    # ===== REPORTE FINAL =====
    print("\n" + "=" * 70)
    print("🏁 ANÁLISIS FINALIZADO")
    print("=" * 70)
    print(f"📊 Solicitudes procesadas: {reporte['procesadas']}/{total}")
    print(f"✅ Validadas automáticamente: {reporte['validadas_auto']} ({round(reporte['validadas_auto']/total*100, 1)}%)")
    print(f"🌟 Aprobaciones sugeridas (score ≥70): {reporte['aprobadas_sugeridas']}")
    print(f"⚖️ Requieren consenso (score 50-69): {reporte['requieren_consenso']}")
    print(f"⚠️ Rechazos sugeridos (score <50): {reporte['rechazadas_auto']}")
    print(f"❌ Errores: {reporte['errores']}")
    print("=" * 70)
    
    return reporte
