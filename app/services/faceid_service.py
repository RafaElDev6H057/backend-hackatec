# app/services/faceid_service.py

import requests
from typing import Dict, Optional, Tuple
from io import BytesIO
import os

# ============================================
# CONFIGURACIÓN DE FACE++ API
# ============================================
API_KEY = "6McDnAJVm0xx9oFmOe-9IXe0EVB-XptO"
API_SECRET = "3Y7jiiuHxFrSXFT4WXGBt4lTdyvvHkFx"
COMPARE_URL = "https://api-us.faceplusplus.com/facepp/v3/compare"

# Umbral de confianza (0-100)
CONFIDENCE_THRESHOLD = 75

# ============================================
# FUNCIÓN: CONVERTIR PDF A IMAGEN
# ============================================
# ============================================
# FUNCIÓN: CONVERTIR PDF A IMAGEN
# ============================================
def convertir_pdf_a_imagen(pdf_bytes: bytes) -> Optional[bytes]:
    """
    Convierte la primera página de un PDF a imagen JPG usando PyMuPDF.
    
    Args:
        pdf_bytes: Bytes del archivo PDF
    
    Returns:
        Bytes de la imagen JPG o None si falla
    """
    try:
        import fitz  # PyMuPDF
        from PIL import Image
        
        print("📄 Convirtiendo PDF a imagen con PyMuPDF...")
        
        # Abrir PDF desde bytes
        pdf_document = fitz.open(stream=pdf_bytes, filetype="pdf")
        
        if pdf_document.page_count == 0:
            print("❌ El PDF no tiene páginas")
            return None
        
        # Obtener la primera página
        page = pdf_document[0]
        
        # Convertir página a imagen (pixmap)
        # zoom=2 para mejor calidad (300 DPI aprox)
        mat = fitz.Matrix(2, 2)
        pix = page.get_pixmap(matrix=mat)
        
        # Convertir pixmap a bytes JPG
        img_bytes = pix.tobytes("jpeg")
        
        pdf_document.close()
        
        print(f"✅ PDF convertido a imagen JPG ({len(img_bytes)} bytes)")
        
        return img_bytes
        
    except ImportError:
        print("❌ Error: Necesitas instalar PyMuPDF")
        print("   Instala con: pip install PyMuPDF")
        return None
    
    except Exception as e:
        print(f"❌ Error al convertir PDF: {e}")
        import traceback
        traceback.print_exc()
        return None



# ============================================
# FUNCIÓN: DESCARGAR DESDE URL
# ============================================
def descargar_imagen_desde_url(url: str) -> Optional[bytes]:
    """
    Descarga una imagen o PDF desde una URL.
    Si es PDF, lo convierte a imagen.
    
    Args:
        url: URL de la imagen o PDF
    
    Returns:
        Bytes de la imagen o None si falla
    """
    try:
        print(f"🌐 Descargando desde URL: {url}")
        
        response = requests.get(url, timeout=30)
        
        if response.status_code != 200:
            print(f"❌ Error al descargar: HTTP {response.status_code}")
            return None
        
        content_type = response.headers.get("Content-Type", "").lower()
        file_bytes = response.content
        
        print(f"📦 Descargado: {len(file_bytes)} bytes, tipo: {content_type}")
        
        # Si es PDF, convertir a imagen
        if "pdf" in content_type or url.lower().endswith(".pdf"):
            print("📄 Detectado PDF, convirtiendo a imagen...")
            file_bytes = convertir_pdf_a_imagen(file_bytes)
            
            if file_bytes is None:
                return None
        
        return file_bytes
        
    except requests.exceptions.RequestException as e:
        print(f"❌ Error al descargar desde URL: {e}")
        return None
    
    except Exception as e:
        print(f"❌ Error inesperado al descargar: {e}")
        return None


# ============================================
# FUNCIÓN: CARGAR IMAGEN (Local o URL)
# ============================================
def cargar_imagen(ruta_o_url: str) -> Optional[bytes]:
    """
    Carga una imagen desde ruta local o URL.
    Detecta automáticamente si es URL o archivo local.
    
    Args:
        ruta_o_url: Ruta local o URL de la imagen
    
    Returns:
        Bytes de la imagen o None si falla
    """
    # Detectar si es URL
    if ruta_o_url.startswith("http://") or ruta_o_url.startswith("https://"):
        return descargar_imagen_desde_url(ruta_o_url)
    
    # Es archivo local
    try:
        if not os.path.exists(ruta_o_url):
            print(f"❌ Archivo no encontrado: {ruta_o_url}")
            return None
        
        with open(ruta_o_url, "rb") as f:
            file_bytes = f.read()
        
        print(f"📁 Archivo local cargado: {len(file_bytes)} bytes")
        
        # Si es PDF, convertir
        if ruta_o_url.lower().endswith(".pdf"):
            print("📄 Detectado PDF local, convirtiendo a imagen...")
            file_bytes = convertir_pdf_a_imagen(file_bytes)
        
        return file_bytes
        
    except Exception as e:
        print(f"❌ Error al cargar archivo local: {e}")
        return None


# ============================================
# FUNCIÓN PRINCIPAL: COMPARAR ROSTROS
# ============================================
def comparar_rostros(imagen_ine_bytes: bytes, imagen_selfie_bytes: bytes) -> Dict:
    """
    Compara dos imágenes de rostros usando Face++ API.
    
    Args:
        imagen_ine_bytes: Bytes de la imagen de INE (referencia)
        imagen_selfie_bytes: Bytes de la selfie capturada
    
    Returns:
        {
            "match": bool,              # True si son la misma persona
            "confidence": float,        # Score de confianza (0-100)
            "mensaje": str,             # Mensaje descriptivo
            "error": str | None         # Error si algo falló
        }
    """
    try:
        print("🔍 Iniciando comparación de rostros con Face++...")
        
        # Preparar archivos para el request
        files = {
            "image_file1": ("ine.jpg", BytesIO(imagen_ine_bytes), "image/jpeg"),
            "image_file2": ("selfie.jpg", BytesIO(imagen_selfie_bytes), "image/jpeg")
        }
        
        # Datos de autenticación
        data = {
            "api_key": API_KEY,
            "api_secret": API_SECRET
        }
        
        # Hacer request a Face++ API
        response = requests.post(COMPARE_URL, data=data, files=files, timeout=30)
        
        # Verificar status code
        if response.status_code != 200:
            print(f"❌ Error HTTP {response.status_code}: {response.text}")
            return {
                "match": False,
                "confidence": 0.0,
                "mensaje": f"Error al conectar con el servicio de verificación facial",
                "error": f"HTTP {response.status_code}"
            }
        
        # Parsear respuesta JSON
        result = response.json()
        print(f"📊 Respuesta de Face++: {result}")
        
        # Verificar si hay errores en la respuesta
        if "error_message" in result:
            error_msg = result["error_message"]
            print(f"❌ Error de Face++: {error_msg}")
            
            # Mensajes amigables según el error
            if "INVALID_IMAGE_SIZE" in error_msg:
                mensaje_amigable = "La imagen es demasiado grande o pequeña. Intenta con otra foto."
            elif "IMAGE_ERROR_UNSUPPORTED_FORMAT" in error_msg:
                mensaje_amigable = "Formato de imagen no soportado. Usa JPG o PNG."
            elif "INVALID_IMAGE_URL" in error_msg:
                mensaje_amigable = "No se pudo cargar la imagen. Verifica que sea válida."
            else:
                mensaje_amigable = "Error al procesar las imágenes."
            
            return {
                "match": False,
                "confidence": 0.0,
                "mensaje": mensaje_amigable,
                "error": error_msg
            }
        
        # Verificar que exista el campo "confidence"
        if "confidence" not in result:
            print("❌ No se detectaron rostros en una o ambas imágenes")
            return {
                "match": False,
                "confidence": 0.0,
                "mensaje": "No se detectó un rostro claro en una o ambas imágenes. Asegúrate de que tu cara sea visible.",
                "error": "NO_FACE_DETECTED"
            }
        
        # Obtener confidence score
        confidence = result["confidence"]
        
        # Determinar si hay match
        is_match = confidence >= CONFIDENCE_THRESHOLD
        
        # Mensaje descriptivo
        if is_match:
            if confidence >= 90:
                mensaje = f"✅ Identidad verificada con alta confianza ({confidence:.1f}%)"
            elif confidence >= 80:
                mensaje = f"✅ Identidad verificada ({confidence:.1f}%)"
            else:
                mensaje = f"✅ Identidad verificada con confianza aceptable ({confidence:.1f}%)"
        else:
            if confidence >= 60:
                mensaje = f"⚠️ Similitud moderada ({confidence:.1f}%). Por favor, intenta de nuevo con mejor iluminación."
            elif confidence >= 40:
                mensaje = f"❌ Baja similitud ({confidence:.1f}%). Las imágenes no parecen ser de la misma persona."
            else:
                mensaje = f"❌ No hay coincidencia ({confidence:.1f}%). Las imágenes son de personas diferentes."
        
        print(f"{'✅' if is_match else '❌'} Resultado: match={is_match}, confidence={confidence:.2f}%")
        
        return {
            "match": is_match,
            "confidence": round(confidence, 2),
            "mensaje": mensaje,
            "error": None
        }
        
    except requests.exceptions.Timeout:
        print("❌ Timeout al conectar con Face++ API")
        return {
            "match": False,
            "confidence": 0.0,
            "mensaje": "El servicio de verificación facial tardó demasiado. Intenta de nuevo.",
            "error": "TIMEOUT"
        }
    
    except requests.exceptions.RequestException as e:
        print(f"❌ Error de conexión: {e}")
        return {
            "match": False,
            "confidence": 0.0,
            "mensaje": "Error de conexión con el servicio de verificación facial.",
            "error": str(e)
        }
    
    except Exception as e:
        print(f"❌ Error inesperado: {e}")
        import traceback
        traceback.print_exc()
        return {
            "match": False,
            "confidence": 0.0,
            "mensaje": "Error inesperado al verificar la identidad. Intenta de nuevo.",
            "error": str(e)
        }


# ============================================
# FUNCIÓN AUXILIAR: VALIDAR IMAGEN
# ============================================
def validar_imagen(imagen_bytes: bytes) -> Tuple[bool, Optional[str]]:
    """
    Valida que los bytes sean una imagen válida.
    
    Args:
        imagen_bytes: Bytes de la imagen
    
    Returns:
        (es_valida, mensaje_error)
    """
    
    # Verificar que no esté vacío
    if len(imagen_bytes) == 0:
        return False, "La imagen está vacía"
    
    # Verificar tamaño en bytes (máx 5MB para ser más permisivo)
    if len(imagen_bytes) > 5 * 1024 * 1024:
        return False, "El archivo es demasiado grande (máx 5MB)."
    
    try:
        from PIL import Image
        
        # Crear buffer desde bytes
        buffer = BytesIO(imagen_bytes)
        
        # Intentar abrir y verificar
        with Image.open(buffer) as img:
            # Verificar formato
            formato = img.format
            if formato not in ["JPEG", "PNG", "JPG"]:
                return False, f"Formato no soportado: {formato}. Usa JPG o PNG."
            
            # Verificar dimensiones
            width, height = img.size
            
            if width < 50 or height < 50:
                return False, f"Imagen demasiado pequeña: {width}x{height}. Mínimo 50x50 píxeles."
            
            if width > 8192 or height > 8192:
                return False, f"Imagen demasiado grande: {width}x{height}. Máximo 8192x8192 píxeles."
            
            print(f"✅ Imagen válida: {formato}, {width}x{height}, {len(imagen_bytes)} bytes")
            return True, None
        
    except Exception as e:
        print(f"❌ Error al validar imagen: {e}")
        return False, f"No se pudo procesar la imagen. Asegúrate de que sea un archivo JPG o PNG válido."

# ============================================
# FUNCIÓN DE PRUEBA
# ============================================
if __name__ == "__main__":
    """
    Función de prueba para desarrollo local.
    Uso: 
        python -m app.services.faceid_service <ruta_ine> <ruta_selfie>
        python -m app.services.faceid_service <url_ine> <url_selfie>
    """
    import sys
    
    if len(sys.argv) < 3:
        print("Uso: python -m app.services.faceid_service <ruta_ine> <ruta_selfie>")
        print("     Soporta rutas locales o URLs")
        sys.exit(1)
    
    ine_path = sys.argv[1]
    selfie_path = sys.argv[2]
    
    # Cargar archivos (local o URL)
    print("\n📥 Cargando imágenes...")
    ine_bytes = cargar_imagen(ine_path)
    selfie_bytes = cargar_imagen(selfie_path)
    
    if ine_bytes is None:
        print("❌ No se pudo cargar la imagen de INE")
        sys.exit(1)
    
    if selfie_bytes is None:
        print("❌ No se pudo cargar la selfie")
        sys.exit(1)
    
    # Validar imágenes
    print("\n📋 Validando imágenes...")
    valida_ine, error_ine = validar_imagen(ine_bytes)
    valida_selfie, error_selfie = validar_imagen(selfie_bytes)
    
    if not valida_ine:
        print(f"❌ INE inválida: {error_ine}")
        sys.exit(1)
    
    if not valida_selfie:
        print(f"❌ Selfie inválida: {error_selfie}")
        sys.exit(1)
    
    # Comparar
    print("\n🔍 Comparando rostros...")
    resultado = comparar_rostros(ine_bytes, selfie_bytes)
    
    # Mostrar resultado
    print("\n" + "="*60)
    print("RESULTADO DE VERIFICACIÓN FACIAL")
    print("="*60)
    print(f"Match: {resultado['match']}")
    print(f"Confidence: {resultado['confidence']}%")
    print(f"Mensaje: {resultado['mensaje']}")
    if resultado['error']:
        print(f"Error: {resultado['error']}")
    print("="*60 + "\n")
