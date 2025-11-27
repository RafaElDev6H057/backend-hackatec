# app/services/ai_service.py

import os
import json
import time
import requests
import google.generativeai as genai  # type: ignore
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
# FUNCIÓN: ANALIZAR UNA SOLICITUD INDIVIDUAL (✅ NUEVA FIRMA)
# ============================================================
def analizar_solicitud_individual(solicitud: Solicitud) -> dict:
    """
    Procesa UNA solicitud completa con IA multimodal.
    
    Args:
        solicitud: Objeto Solicitud de SQLModel
    
    Retorna dict con:
    - match_score: float (0-100)
    - razon: str (feedback principal)
    - detalles: dict (JSON con info extendida)
    - requiere_consenso: bool
    """
    resultado = {
        "match_score": 0.0,
        "razon": "",
        "detalles": {},
        "requiere_consenso": False
    }
    
    try:
        if not model:
            resultado["razon"] = "Modelo IA no cargado. Verifica GEMINI_API_KEY en .env"
            return resultado
        
        # ============================================================
        # PASO 1: VALIDACIÓN DE INE CON IA (OCR + VERIFICACIÓN)
        # ============================================================
        bytes_ine = descargar_bytes(solicitud.ineUrl)
        
        if not bytes_ine:
            resultado["razon"] = "No se pudo descargar el PDF de INE"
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
2. ¿Contiene la CURP: '{solicitud.curp}'?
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
        
        validacion_ine = False
        
        try:
            resp_ine = model.generate_content([
                {"mime_type": "application/pdf", "data": bytes_ine},
                prompt_ine
            ])
            
            texto_limpio = limpiar_json_gemini(resp_ine.text)
            json_ine = json.loads(texto_limpio)
            
            resultado["detalles"]["ine_confianza"] = json_ine.get("confianza", 0)
            resultado["detalles"]["ine_observaciones"] = json_ine.get("observaciones", "")
            
            if json_ine.get("es_valida") and json_ine.get("confianza", 0) >= 70:
                validacion_ine = True
                print(f"  ✅ INE validada. Confianza: {json_ine.get('confianza')}%")
            else:
                resultado["razon"] = f"INE rechazada. Confianza: {json_ine.get('confianza', 0)}%. {json_ine.get('observaciones', '')}"
                print(f"  ❌ INE rechazada: {resultado['razon']}")
                return resultado
                
        except json.JSONDecodeError as e:
            resultado["razon"] = f"INE: Error al parsear JSON de la IA: {e}"
            print(f"  ❌ {resultado['razon']}")
            return resultado
        except Exception as e:
            resultado["razon"] = f"INE: Error en análisis: {e}"
            print(f"  ❌ {resultado['razon']}")
            return resultado
        
        # ============================================================
        # PASO 2: EVALUACIÓN DE CV (Solo si INE fue validada)
        # ============================================================
        if validacion_ine and solicitud.apoyo_obj:
            bytes_cv = descargar_bytes(solicitud.cvUrl)
            
            if not bytes_cv:
                resultado["razon"] = "INE OK pero no se pudo descargar CV"
                resultado["detalles"]["cv_descarga"] = "FALLO"
                return resultado
            
            resultado["detalles"]["cv_descarga"] = "OK"
            
            # ✅ FIX: Usar .desc en lugar de .descripcion
            perfil_curso_str = f"""
CURSO: {solicitud.apoyo_obj.nombre}
KEYWORDS: {solicitud.apoyo_obj.keywords}
DESCRIPCIÓN: {solicitud.apoyo_obj.desc}
PRERREQUISITOS: {solicitud.apoyo_obj.prerrequisitos}
"""
            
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
                
                texto_limpio_cv = limpiar_json_gemini(resp_cv.text)
                json_cv = json.loads(texto_limpio_cv)
                
                resultado["match_score"] = float(json_cv.get("score", 0))
                resultado["razon"] = json_cv.get("razon", "Sin razón proporcionada")
                
                resultado["detalles"]["fortalezas"] = json_cv.get("fortalezas", [])
                resultado["detalles"]["areas_mejora"] = json_cv.get("areas_mejora", [])
                resultado["detalles"]["nivel_estimado"] = json_cv.get("nivel_estimado", "No especificado")
                resultado["detalles"]["recomendacion_ia"] = json_cv.get("recomendacion", "REVISAR")
                
                # Determinar si requiere consenso
                if 50 <= resultado["match_score"] < 70:
                    resultado["requiere_consenso"] = True
                
                print(f"  📊 Score: {resultado['match_score']} | Recomendación: {json_cv.get('recomendacion')}")
                
            except json.JSONDecodeError as e:
                resultado["razon"] = f"CV: Error al parsear JSON de la IA: {e}"
                print(f"  ❌ {resultado['razon']}")
            except Exception as e:
                resultado["razon"] = f"CV: Error en análisis: {e}"
                print(f"  ❌ {resultado['razon']}")
                
    except Exception as e:
        resultado["razon"] = f"Error general en análisis: {str(e)}"
        print(f"  ❌ {resultado['razon']}")
    
    return resultado
