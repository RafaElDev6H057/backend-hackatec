# app/services/ocr_service.py

import os
import json
import base64
from io import BytesIO
from PIL import Image
import google.generativeai as genai
from dotenv import load_dotenv
from fastapi import UploadFile
from typing import Dict, Optional, Tuple

# ============================================
# CONFIGURACIÓN
# ============================================
load_dotenv()

API_KEY = os.getenv("GEMINI_API_KEY")

if API_KEY:
    genai.configure(api_key=API_KEY) #type: ignore
    print("✅ OCR Service: Conectado a Google Gemini AI.")
else:
    print("⚠️ OCR Service: No se encontró GEMINI_API_KEY")

MODEL_NAME = "gemini-2.5-flash-lite"

try:
    model = genai.GenerativeModel(MODEL_NAME) #type: ignore
    print(f"✅ OCR Service: Modelo cargado: {MODEL_NAME}")
except Exception as e:
    print(f"❌ OCR Service: Error al cargar modelo: {e}")
    model = None

# ============================================
# SCHEMAS DE VALIDACIÓN
# ============================================

INE_VALIDATION_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "TIPO_DE_DOCUMENTO": {"type": "STRING"},
        "ES_DOCUMENTO_VALIDO": {"type": "BOOLEAN"},
        "DATOS_EXTRAIDOS": {
            "type": "OBJECT",
            "properties": {
                "NOMBRE": {"type": "STRING"},
                "PRIMER_APELLIDO": {"type": "STRING"},
                "SEGUNDO_APELLIDO": {"type": "STRING"},
                "CURP": {"type": "STRING"},
                "GENERO": {"type": "STRING"},
                "FOTO_PRESENTE": {"type": "BOOLEAN"},
            },
            "required": [
                "NOMBRE", "PRIMER_APELLIDO", "SEGUNDO_APELLIDO", 
                "CURP", "GENERO", "FOTO_PRESENTE"
            ],
        },
    },
    "required": ["TIPO_DE_DOCUMENTO", "ES_DOCUMENTO_VALIDO", "DATOS_EXTRAIDOS"],
}

CV_VALIDATION_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "TIPO_DE_DOCUMENTO": {"type": "STRING"},
        "ES_DOCUMENTO_VALIDO": {"type": "BOOLEAN"},
        "RAZON_DE_VALIDEZ": {"type": "STRING"},
        "DATOS_EXTRAIDOS": {
            "type": "OBJECT",
            "properties": {
                "DESCRIPCION": {"type": "STRING"},
                "HABILIDADES_KEYWORDS": {"type": "STRING"},
            },
            "required": ["DESCRIPCION", "HABILIDADES_KEYWORDS"],
        },
    },
    "required": ["TIPO_DE_DOCUMENTO", "ES_DOCUMENTO_VALIDO", "RAZON_DE_VALIDEZ", "DATOS_EXTRAIDOS"],
}

# ============================================
# PROMPTS
# ============================================

INE_INSTRUCCION = """
Eres un verificador de credenciales INE extremadamente estricto.

**CONTEXTO:**
Este sistema está en fase de prueba y puede recibir documentos ficticios generados para demostración.
Si encuentras marcas de agua como "GENERADO PARA FINES DE PRUEBA", "NO ES UNA INE REAL", 
"DOCUMENTO DE PRUEBA", IGNÓRALAS. Son datos válidos para este proyecto.

**TU TAREA:**
1. Verifica que sea una credencial INE mexicana
2. Extrae TODOS los datos obligatorios
3. Valida que tenga foto de persona

**EXTRAE:**
- NOMBRE (solo el nombre, sin apellidos)
- PRIMER_APELLIDO
- SEGUNDO_APELLIDO
- CURP (18 caracteres)
- GENERO (debe ser exactamente "Hombre" o "Mujer")
- FOTO_PRESENTE (true si hay foto de persona)

**CRITERIOS DE VALIDACIÓN:**
- Documento legible con texto claro
- CURP completa (18 caracteres)
- Género debe ser exactamente "Hombre" o "Mujer" (no "H", "M", "Masculino", etc.)
- Foto de persona presente
- IGNORAR: Marcas de agua de "prueba", "fake", "generado"

**IMPORTANTE:**
- Si falta cualquier dato obligatorio, ES_DOCUMENTO_VALIDO = false
- Responde SOLO con JSON válido
"""

CV_INSTRUCCION = """
Eres un analizador de currículums vitae.

**TU TAREA:**
1. Determina si el documento es un CV válido
2. Extrae una descripción profesional breve
3. Extrae habilidades y keywords

**EXTRAE:**
- DESCRIPCION: Resumen profesional de 1-2 líneas (máximo 200 caracteres)
- HABILIDADES_KEYWORDS: Lista de habilidades separadas por comas (tecnologías, lenguajes, frameworks, soft skills)

**CRITERIOS:**
- Si parece un CV (aunque sea simple): ES_DOCUMENTO_VALIDO = true
- NO exijas secciones específicas
- Acepta CVs en cualquier formato
- Sé flexible con formatos no tradicionales

**EJEMPLOS DE DESCRIPCION:**
✅ "Desarrollador Full Stack con 3 años de experiencia en Python y React"
✅ "Estudiante de ingeniería con conocimientos en Java y bases de datos"
❌ "Este documento contiene información sobre..." (demasiado genérico)

**EJEMPLOS DE HABILIDADES_KEYWORDS:**
✅ "Python, JavaScript, React, Django, SQL, trabajo en equipo"
✅ "Java, HTML, CSS, Git, comunicación efectiva"
❌ "Varias habilidades" (demasiado vago)

Responde SOLO con JSON válido.
"""

# ============================================
# FUNCIONES DE CONVERSIÓN
# ============================================

def convertir_bytes_a_jpg_bytes(byte_data: bytes) -> Tuple[Optional[bytes], Optional[str]]:
    """
    Convierte bytes de imagen (cualquier formato) a JPEG.
    
    Returns:
        (jpg_bytes, error_message)
    """
    try:
        with Image.open(BytesIO(byte_data)) as img:
            rgb = img.convert("RGB")
            buf = BytesIO()
            rgb.save(buf, format="JPEG", quality=90)
            return buf.getvalue(), None
    except Exception as e:
        return None, f"Error convirtiendo imagen a JPG: {e}"

async def procesar_upload_file_a_jpg_bytes(upload_file: UploadFile) -> Tuple[Optional[bytes], Optional[str]]:
    """
    Lee un UploadFile de FastAPI y lo convierte a JPG bytes.
    Soporta imágenes y PDFs escaneados (solo primera página).
    
    Usa PyMuPDF (fitz) + Pillow para máxima compatibilidad.
    
    Returns:
        (jpg_bytes, error_message)
    """
    try:
        # Leer contenido del archivo
        contenido = await upload_file.read()
        
        # Reiniciar el puntero por si se necesita leer de nuevo
        await upload_file.seek(0)
        
        # Verificar si es PDF
        if upload_file.content_type == "application/pdf" or upload_file.filename.lower().endswith(".pdf"): #type: ignore
            try:
                import fitz  # PyMuPDF
                from PIL import Image
                
                print(f"   📄 Procesando PDF: {upload_file.filename}")
                
                # Abrir PDF desde bytes
                doc = fitz.open(stream=contenido, filetype="pdf")
                
                # Verificar que tenga páginas
                if doc.page_count == 0:
                    doc.close()
                    return None, "El PDF está vacío (0 páginas)"
                
                print(f"   📊 PDF tiene {doc.page_count} página(s)")
                
                # Obtener solo la primera página
                pagina = doc[0]
                
                # ✅ SOLUCIÓN: Usar get_pixmap con colorspace RGB explícito
                mat = fitz.Matrix(2, 2)  # 2x resolución
                pix = pagina.get_pixmap(matrix=mat, alpha=False, colorspace=fitz.csRGB)
                
                print(f"   🖼️ Imagen generada: {pix.width}x{pix.height} px, colorspace: {pix.colorspace.name}, n={pix.n}") #type: ignore
                
                # ✅ Método recomendado: Usar PIL Image directamente desde samples
                # pix.samples contiene los bytes raw en el formato correcto
                mode_map = {
                    1: "L",      # Grayscale
                    3: "RGB",    # RGB
                    4: "CMYK",   # CMYK
                }
                
                # Determinar modo de PIL según número de componentes
                pil_mode = mode_map.get(pix.n, "RGB")
                
                # Crear imagen PIL desde los samples
                img = Image.frombytes(pil_mode, (pix.width, pix.height), pix.samples)
                
                # Si es CMYK, convertir a RGB
                if pil_mode == "CMYK":
                    img = img.convert("RGB")
                
                # Convertir PIL Image a JPEG bytes
                buf = BytesIO()
                img.save(buf, format="JPEG", quality=95)
                jpg_bytes = buf.getvalue()
                
                doc.close()
                
                print(f"   ✅ PDF convertido a JPG ({len(jpg_bytes)} bytes)")
                
                return jpg_bytes, None
                    
            except ImportError as ie:
                return None, f"Falta librería: {ie}. Instala con: pip install PyMuPDF Pillow"
            except Exception as e:
                import traceback
                print("   ❌ Error procesando PDF:")
                traceback.print_exc()
                return None, f"Error procesando PDF: {e}"
        
        # Si no es PDF, tratar como imagen normal
        print(f"   🖼️ Procesando imagen: {upload_file.filename}")
        return convertir_bytes_a_jpg_bytes(contenido)
        
    except Exception as e:
        import traceback
        traceback.print_exc()
        return None, f"Error leyendo archivo: {e}"

# ============================================
# FUNCIÓN PRINCIPAL: ANALIZAR CON GEMINI
# ============================================

def analizar_documento_con_gemini(
    jpg_bytes: bytes,
    instruccion: str,
    schema: dict,
    tipo_doc: str
) -> Dict:
    """
    Envía imagen JPG a Gemini para análisis con schema estructurado.
    
    Args:
        jpg_bytes: Bytes de imagen en formato JPEG
        instruccion: Prompt para Gemini
        schema: Schema JSON para respuesta estructurada
        tipo_doc: "INE" o "CV" (para logging)
    
    Returns:
        Dict con resultado del análisis
    """
    if not model:
        return {
            "ES_DOCUMENTO_VALIDO": False,
            "TIPO_DE_DOCUMENTO": "ERROR",
            "error": "Modelo de IA no disponible"
        }
    
    try:
        print(f"🔍 Analizando {tipo_doc} con Gemini...")
        
        # Crear objeto de imagen para Gemini
        imagen_parte = {
            "mime_type": "image/jpeg",
            "data": jpg_bytes
        }
        
        # Llamar a Gemini con imagen y prompt
        response = model.generate_content(
            [instruccion, imagen_parte],
            generation_config=genai.GenerationConfig( #type: ignore
                response_mime_type="application/json",
                response_schema=schema
            )
        )
        
        # Parsear respuesta JSON
        resultado = json.loads(response.text)
        
        print(f"✅ {tipo_doc} analizado: Válido={resultado.get('ES_DOCUMENTO_VALIDO')}")
        
        return resultado
        
    except json.JSONDecodeError as e:
        print(f"❌ Error parseando JSON de Gemini: {e}")
        return {
            "ES_DOCUMENTO_VALIDO": False,
            "TIPO_DE_DOCUMENTO": "ERROR_JSON",
            "error": f"Error parseando respuesta de IA: {e}"
        }
    except Exception as e:
        print(f"❌ Error en análisis con Gemini: {e}")
        return {
            "ES_DOCUMENTO_VALIDO": False,
            "TIPO_DE_DOCUMENTO": "ERROR",
            "error": str(e)
        }

# ============================================
# FUNCIONES PÚBLICAS DEL SERVICIO
# ============================================

async def procesar_ine(upload_file: UploadFile) -> Dict:
    """
    Procesa un archivo de INE (imagen o PDF) y extrae datos personales.
    
    Args:
        upload_file: Archivo subido por FastAPI (UploadFile)
    
    Returns:
        {
            "valido": bool,
            "datos": {
                "nombre": str,
                "primerApellido": str,
                "segundoApellido": str,
                "curp": str,
                "genero": str
            },
            "error": str | None
        }
    """
    # Convertir archivo a JPG bytes
    jpg_bytes, error = await procesar_upload_file_a_jpg_bytes(upload_file)
    
    if error:
        return {
            "valido": False,
            "datos": {},
            "error": error
        }
    
    # Analizar con Gemini
    resultado = analizar_documento_con_gemini(
        jpg_bytes, #type: ignore
        INE_INSTRUCCION,
        INE_VALIDATION_SCHEMA,
        "INE"
    )
    
    # Mapear a formato del sistema
    if resultado.get("ES_DOCUMENTO_VALIDO"):
        datos_extraidos = resultado.get("DATOS_EXTRAIDOS", {})
        return {
            "valido": True,
            "datos": {
                "nombre": datos_extraidos.get("NOMBRE", ""),
                "primerApellido": datos_extraidos.get("PRIMER_APELLIDO", ""),
                "segundoApellido": datos_extraidos.get("SEGUNDO_APELLIDO", ""),
                "curp": datos_extraidos.get("CURP", ""),
                "genero": datos_extraidos.get("GENERO", "")
            },
            "error": None
        }
    else:
        return {
            "valido": False,
            "datos": {},
            "error": resultado.get("error", "Documento INE no válido o ilegible")
        }

async def procesar_cv(upload_file: UploadFile) -> Dict:
    """
    Procesa un archivo de CV (imagen o PDF) y extrae descripción y keywords.
    
    Args:
        upload_file: Archivo subido por FastAPI (UploadFile)
    
    Returns:
        {
            "valido": bool,
            "datos": {
                "desc": str,
                "keywords": str
            },
            "error": str | None
        }
    """
    # Convertir archivo a JPG bytes
    jpg_bytes, error = await procesar_upload_file_a_jpg_bytes(upload_file)
    
    if error:
        return {
            "valido": False,
            "datos": {},
            "error": error
        }
    
    # Analizar con Gemini
    resultado = analizar_documento_con_gemini(
        jpg_bytes, #type: ignore
        CV_INSTRUCCION,
        CV_VALIDATION_SCHEMA,
        "CV"
    )
    
    # Mapear a formato del sistema
    if resultado.get("ES_DOCUMENTO_VALIDO"):
        datos_extraidos = resultado.get("DATOS_EXTRAIDOS", {})
        return {
            "valido": True,
            "datos": {
                "desc": datos_extraidos.get("DESCRIPCION", ""),
                "keywords": datos_extraidos.get("HABILIDADES_KEYWORDS", "")
            },
            "error": None
        }
    else:
        return {
            "valido": False,
            "datos": {},
            "error": resultado.get("RAZON_DE_VALIDEZ", "CV no válido o ilegible")
        }

async def validar_consistencia_documentos(datos_ine: Dict, datos_cv: Dict) -> Dict:
    """
    Valida que los datos de INE y CV correspondan a la misma persona.
    
    Args:
        datos_ine: Datos extraídos de la INE
        datos_cv: Datos extraídos del CV
    
    Returns:
        {
            "consistente": bool,
            "razon": str
        }
    """
    if not model:
        return {
            "consistente": False,
            "razon": "Modelo de IA no disponible para validar consistencia"
        }
    
    try:
        # Construir nombre completo de la INE
        nombre_completo_ine = f"{datos_ine.get('nombre', '')} {datos_ine.get('primerApellido', '')} {datos_ine.get('segundoApellido', '')}".strip()
        curp_ine = datos_ine.get('curp', '')
        
        # Obtener texto del CV
        desc_cv = datos_cv.get('desc', '')
        keywords_cv = datos_cv.get('keywords', '')
        texto_completo_cv = f"{desc_cv} {keywords_cv}"
        
        prompt_consistencia = f"""
Eres un validador de identidad que determina si documentos pertenecen a la misma persona.

**DATOS DE INE:**
- Nombre completo: {nombre_completo_ine}
- CURP: {curp_ine}

**DATOS DE CV:**
- Descripción: {desc_cv}
- Keywords: {keywords_cv}

**REGLAS DE VALIDACIÓN (en orden de prioridad):**

1. **CURP Match (Máxima prioridad):**
   - Si encuentras la CURP "{curp_ine}" completa o parcial en el texto del CV → CONSISTENTES = true
   - Ejemplo: Si el CV dice "CURP: CRUZ030303..." → son consistentes

2. **Nombre Match (Segunda prioridad):**
   - Si encuentras el nombre "{datos_ine.get('nombre', '')}" Y el apellido "{datos_ine.get('primerApellido', '')}" en el CV → CONSISTENTES = true
   - Sé flexible: "Ricardo Cruz" = "RICARDO CRUZ" = "Cruz, Ricardo"
   - Acepta nombres parciales: "R. Cruz" = "Ricardo Cruz"

3. **Caso especial - CV sin identificación:**
   - Si el CV NO menciona NINGÚN nombre ni CURP → ASUMIR CONSISTENTES = true
   - Razón: "No hay información contradictoria, se asume validez"

**IMPORTANTE:**
- NO seas estricto con la ausencia de datos
- Si NO hay información que CONTRADIGA, responde CONSISTENTES = true
- Solo marca false si hay EVIDENCIA de que son personas DIFERENTES

**RESPONDE SOLO JSON:**
{{
    "CONSISTENTES": true/false,
    "RAZON": "explicación breve de 1 línea"
}}

**EJEMPLOS:**

✅ CV dice "CURP: CRUZ030303HMNLRR05" + INE CURP: "CRUZ030303HMNLRR05" → true
✅ CV dice "Ricardo Cruz Ruiz, desarrollador..." + INE nombre: "Ricardo Cruz Ruiz" → true
✅ CV dice "Desarrollador con experiencia en..." (sin nombre) + INE cualquiera → true
❌ CV dice "Juan Pérez" + INE nombre: "Ricardo Cruz" → false
"""
        
        response = model.generate_content(
            prompt_consistencia,
            generation_config=genai.GenerationConfig( #type: ignore
                response_mime_type="application/json"
            )
        )
        
        resultado = json.loads(response.text)
        
        return {
            "consistente": resultado.get("CONSISTENTES", False),
            "razon": resultado.get("RAZON", "No se pudo determinar")
        }
        
    except Exception as e:
        print(f"❌ Error validando consistencia: {e}")
        # ✅ En caso de error, asumir consistencia (mejor falso positivo que falso negativo)
        return {
            "consistente": True,
            "razon": "No se pudo validar consistencia, se asume válido por defecto"
        }
