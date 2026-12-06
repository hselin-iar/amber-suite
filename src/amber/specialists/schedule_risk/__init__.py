"""Schedule & Procurement Delivery Risk specialist package."""

from amber.core.contract.tasks.schedule_risk import DOMAIN_EVENTS
from amber.specialists.schedule_risk.calcs import CALCS, register_schedule_risk_calcs
from amber.specialists.schedule_risk.prompts import (
    SCHEDULE_RISK_PROMPTS,
    register_schedule_risk_agent,
)
from amber.specialists.schedule_risk.specialist import ScheduleRiskSpecialist

register_schedule_risk_calcs()
register_schedule_risk_agent()

SPECIALIST = ScheduleRiskSpecialist

__all__ = [
    "CALCS",
    "DOMAIN_EVENTS",
    "SCHEDULE_RISK_PROMPTS",
    "SPECIALIST",
    "ScheduleRiskSpecialist",
]
