"""
AI Health Companion - Vertical-Agnostic Tool Registry
Section 5 of Design Spec v2.

Declares the platform contract:
Each tool declares its input schema, grounding source, validator rules, and eval suite ID.
Health is vertical #1; other domains (habits, general tasks) plug in without modifying
the safety architecture.
"""

from typing import Dict, Any, Type, Callable, List, Optional
from pydantic import BaseModel

class ToolDefinition(BaseModel):
    name: str
    vertical: str  # e.g., 'health', 'habits', 'life_admin'
    description: str
    input_schema: Any  # Type[BaseModel]
    grounding_source: Optional[str] = None  # e.g., 'openfda', 'rxnorm', 'user_database', 'internal_rules'
    requires_grounding: bool = False
    validator_rules: List[str] = []
    eval_suite_id: str

class ToolRegistry:
    """Registry maintaining active agent tools across verticals"""
    
    def __init__(self):
        self._tools: Dict[str, ToolDefinition] = {}

    def register(self, tool: ToolDefinition) -> None:
        """Register a tool adhering to the grounding and validator contract"""
        self._tools[tool.name] = tool

    def get(self, name: str) -> Optional[ToolDefinition]:
        return self._tools.get(name)

    def list_tools(self, vertical: Optional[str] = None) -> List[ToolDefinition]:
        if vertical:
            return [t for t in self._tools.values() if t.vertical == vertical]
        return list(self._tools.values())

    def get_tool_schemas(self, vertical: Optional[str] = None) -> List[Dict[str, Any]]:
        """Export OpenAI/OpenRouter-compatible function calling schemas"""
        schemas = []
        for tool in self.list_tools(vertical):
            schema = {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                }
            }
            if hasattr(tool.input_schema, "schema"):
                schema["function"]["parameters"] = tool.input_schema.schema()
            schemas.append(schema)
        return schemas

# Global singleton tool registry
registry = ToolRegistry()

# Register core Spec v2 tools
registry.register(ToolDefinition(
    name="schedule_reminder",
    vertical="habits",
    description="Schedule a user-specified reminder or habit nudge with exact time or cron recurrence.",
    input_schema=dict,
    grounding_source="user_dictated",
    requires_grounding=False,
    validator_rules=["max_length"],
    eval_suite_id="eval_reminders_v1"
))

registry.register(ToolDefinition(
    name="check_medication_interaction",
    vertical="health",
    description="Check clinical interactions between two or more medications grounded in official drug labels.",
    input_schema=dict,
    grounding_source="openfda:label",
    requires_grounding=True,
    validator_rules=["no_dose_fabrication", "no_diagnosis_phrasing", "requires_pharmacist_pointer", "requires_source_id"],
    eval_suite_id="eval_medcheck_v1"
))

registry.register(ToolDefinition(
    name="log_symptom_journal",
    vertical="health",
    description="Log user-reported symptoms or health observations into personal timeline without making diagnoses.",
    input_schema=dict,
    grounding_source="user_dictated",
    requires_grounding=False,
    validator_rules=["no_diagnosis_phrasing"],
    eval_suite_id="eval_journal_v1"
))
