"""ClinicFlow AI agent — editable knowledge, prompts, and rules."""

from agent.loader import (
    build_system_instruction,
    get_knowledge_base,
    get_services_catalog,
    get_clinic_profile,
    reload_agent_config,
)

__all__ = [
    "build_system_instruction",
    "get_knowledge_base",
    "get_services_catalog",
    "get_clinic_profile",
    "reload_agent_config",
]
