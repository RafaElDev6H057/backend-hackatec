# app/models.py

from typing import Optional, List
from datetime import datetime
from enum import Enum
from sqlmodel import SQLModel, Field, Relationship


# ============================================================
# ENUM DE ESTADOS - Previene errores de typo
# ============================================================
class EstadoSolicitud(str, Enum):
    """
    Estados válidos del ciclo de vida de una solicitud.
    Basado en la documentación oficial del proyecto.
    """
    EN_CAPTURA = "EN_CAPTURA"
    ENVIADA = "ENVIADA"
    EN_CORRECCION = "EN_CORRECCION"
    VALIDADA = "VALIDADA"
    NO_CUMPLE_PERFIL = "NO_CUMPLE_PERFIL"
    APROBADA = "APROBADA"
    SELECCIONADA = "SELECCIONADA"


# ============================================================
# MODELO: APOYO (CURSO/CERTIFICACIÓN)
# ============================================================
class Apoyo(SQLModel, table=True):
    """
    Catálogo de Apoyos (Cursos y Certificaciones).
    Cada apoyo tiene una capacidad máxima de 10 lugares.
    """
    __tablename__ = "apoyos"  # type: ignore
    
    # Campos obligatorios según documentación
    id: str = Field(primary_key=True, index=True)
    nombre: Optional[str] = None
    desc: Optional[str] = None
    prerrequisitos: Optional[str] = None
    keywords: Optional[str] = None
    tipo: str = Field(default="CURSO")
    capacidad: int = Field(default=10)
    
    # Timestamps
    created_at: datetime = Field(default_factory=datetime.utcnow)
    
    # Relación inversa: Un Apoyo tiene muchas Solicitudes
    solicitudes: List["Solicitud"] = Relationship(back_populates="apoyo_obj")


# ============================================================
# MODELO: SOLICITUD
# ============================================================
class Solicitud(SQLModel, table=True):
    """
    Solicitud de un aspirante para inscribirse en un Apoyo (Curso).
    Incluye campos para validación automática con IA y gestión por evaluadores.
    """
    __tablename__ = "solicitudes"  # type: ignore
    
    # ===== CAMPOS OBLIGATORIOS (Datos del Aspirante) =====
    id: str = Field(primary_key=True, index=True)
    curp: str = Field(unique=True, index=True)
    nombre: str
    primerApellido: str
    segundoApellido: Optional[str] = None
    genero: Optional[str] = None
    desc: Optional[str] = None  # CV resumido / trayectoria
    keywords: Optional[str] = None  # Palabras clave del perfil
    
    # URLs de los documentos (PDFs)
    ineUrl: str
    cvUrl: str
    
    # ===== MÁQUINA DE ESTADOS =====
    estado: EstadoSolicitud = Field(
        default=EstadoSolicitud.ENVIADA,
        sa_column_kwargs={"nullable": False}
    )
    
    # ===== IA & AUTOMATIZACIÓN =====
    # Score de matching (0-100) calculado por IA
    match_score: float = Field(default=0.0)
    
    # Razón/Feedback de la IA sobre la decisión
    razon_ia: Optional[str] = Field(default=None)
    
    # JSON con detalles adicionales del análisis
    # Ejemplo: {"fortalezas": [...], "areas_mejora": [...], "confianza_ine": 95}
    detalles_ia: Optional[str] = Field(default=None)
    
    # Flag de validación automática (1 = validada por IA, 0 = manual)
    validacion_automatica: int = Field(default=0)
    
    # ===== GESTIÓN HUMANA (Módulo B: Evaluadores) =====
    # ID del evaluador asignado
    evaluador_id: Optional[str] = None
    
    # Comentarios del evaluador humano
    comentarios_evaluador: Optional[str] = None
    
    # Flag de consenso: True si requiere evaluación por pares
    requiere_consenso: bool = Field(default=False)
    
    # ===== RELACIÓN CON APOYO (CURSO) =====
    apoyo_id: Optional[str] = Field(default=None, foreign_key="apoyos.id")
    apoyo_obj: Optional[Apoyo] = Relationship(back_populates="solicitudes")
    
    # ===== TIMESTAMPS =====
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)
    
    # ===== RELACIÓN CON HISTORIAL =====
    historial: List["HistorialEstado"] = Relationship(
        back_populates="solicitud",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"}
    )


# ============================================================
# MODELO: HISTORIAL DE ESTADOS (AUDITORÍA)
# ============================================================
class HistorialEstado(SQLModel, table=True):
    """
    Registro de auditoría de todos los cambios de estado de una solicitud.
    Permite trazabilidad completa: quién cambió qué, cuándo y por qué.
    """
    __tablename__ = "historial_estados"  # type: ignore
    
    # ID autoincremental
    id: Optional[int] = Field(default=None, primary_key=True)
    
    # Relación con la solicitud
    solicitud_id: str = Field(foreign_key="solicitudes.id", index=True)
    
    # Estados involucrados en el cambio
    estado_anterior: Optional[str] = None
    estado_nuevo: str
    
    # Responsable del cambio
    # Ejemplos: "IA_AUTOMATICA", "admin", "evaluador1"
    responsable: str
    
    # Comentario opcional explicando el cambio
    comentario: Optional[str] = None
    
    # Timestamp del cambio
    timestamp: datetime = Field(default_factory=datetime.utcnow)
    
    # Relación inversa con Solicitud
    solicitud: Optional["Solicitud"] = Relationship(back_populates="historial")
