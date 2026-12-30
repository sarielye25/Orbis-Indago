"""Independent sub-agent contracts and task-specific tools."""

from .registry import SpecialistDescriptor, SpecialistRegistry, dispatch_once, dispatch_race_candidate

__all__ = ["SpecialistDescriptor", "SpecialistRegistry", "dispatch_once", "dispatch_race_candidate"]
