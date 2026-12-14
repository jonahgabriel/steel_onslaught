"""Opt-in local experiment. The shipped two-tank server uses its own authority."""

from steel_onslaught.v2.squad_workflow.models import AdmissionResult, OrderCommand
from steel_onslaught.v2.squad_workflow.workflow import SquadWorkflow

__all__ = ["AdmissionResult", "OrderCommand", "SquadWorkflow"]
