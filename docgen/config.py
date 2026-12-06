"""Loads a docgen.yaml — the only configuration source the pipeline reads for branding/output
settings (organization name/logo, author, version, footer, visual identity, exporter options).

Generalized from the source engine: that version hardcoded a single company's documentation.yaml
at a fixed repo-root path. Here, load_config() takes an explicit path (or falls back to the
bundled generic default) so callers (PsyCortex's docgen wrapper) can load a different config per
project/tenant without this module knowing anything about "projects" as a concept.
"""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, Field

_DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent / "default_config.yaml"


class Organization(BaseModel):
    nome: str = "Your Organization"
    logo: str | None = None


class VisualIdentity(BaseModel):
    cor_primaria: str = "#0B5FFF"
    cor_secundaria: str = "#111827"
    cor_texto: str = "#1F2933"
    fonte_titulo: str = "Segoe UI"
    fonte_corpo: str = "Segoe UI"


class MermaidConfig(BaseModel):
    motor: str = "mermaid-cli"
    binario: str = "mmdc"


class PdfConfig(BaseModel):
    motor: str = "weasyprint"
    capa: bool = True
    numeracao_pagina: bool = True


class HtmlConfig(BaseModel):
    responsivo: bool = True


class ExportadoresConfig(BaseModel):
    pdf: PdfConfig = Field(default_factory=PdfConfig)
    html: HtmlConfig = Field(default_factory=HtmlConfig)


class DocumentationConfig(BaseModel):
    empresa: Organization = Field(default_factory=Organization)
    autor: str = "DifSec"
    versao: str = "1.0"
    idioma: str = "pt-BR"
    tema: str = "light"
    rodape: str = ""
    tipo_documento_padrao: str = "internal"
    identidade_visual: VisualIdentity = Field(default_factory=VisualIdentity)
    mermaid: MermaidConfig = Field(default_factory=MermaidConfig)
    exportadores: ExportadoresConfig = Field(default_factory=ExportadoresConfig)
    # Not part of the YAML schema — set by load_config() to the directory the config file
    # actually lives in, so exporters can resolve a relative `empresa.logo` path correctly
    # regardless of where the pipeline's output ends up being written.
    base_dir: Path = Field(default_factory=lambda: Path("."), exclude=True)


def load_config(path: Path | None = None) -> DocumentationConfig:
    """Loads a docgen.yaml. Falls back to the bundled generic default if `path` is None or
    doesn't exist — a project need not ship its own docgen.yaml to use the pipeline."""
    config_path = path if (path and path.exists()) else _DEFAULT_CONFIG_PATH
    raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    config = DocumentationConfig.model_validate(raw)
    config.base_dir = config_path.resolve().parent
    return config
