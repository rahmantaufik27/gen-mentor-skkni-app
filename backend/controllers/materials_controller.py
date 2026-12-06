"""
Controller for reading-materials endpoints.

Thin pass-through to MaterialsService, matching the QuizController/
AuthController convention of normalizing exceptions into
{"success": False, "error": ...}.
"""

from services.materials_service import MaterialsService


class MaterialsController:
    """Controller for reading-materials operations."""

    def __init__(self, materials_service: MaterialsService):
        self.materials_service = materials_service

    def get_all_materials(self) -> dict:
        """Get every reading material."""
        try:
            materials = self.materials_service.get_all_materials()
            return {"success": True, "materials": materials}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def get_recommended_materials(self, user_id: str) -> dict:
        """Get materials recommended based on the user's current mastery gaps."""
        try:
            result = self.materials_service.get_recommended_materials(user_id)
            return {"success": True, **result}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def get_all_units(self) -> dict:
        """Get every unit's code + human-readable title."""
        try:
            units = self.materials_service.get_all_units()
            return {"success": True, "units": units}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def generate_learning_material(self, unit_code: str, competency_name: str) -> dict:
        """Generate a learning material using the unit's Neo4j references."""
        try:
            result = self.materials_service.generate_learning_material(unit_code, competency_name)
            return {"success": True, **result}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def list_subtopics(self, unit_code: str, competency_name: str) -> dict:
        """List one short, generated title per reference group for a unit."""
        try:
            result = self.materials_service.list_subtopics(unit_code, competency_name)
            return {"success": True, **result}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def generate_subtopic_material(
        self, unit_code: str, competency_name: str, subtopic_index: int, subtopic_title: str
    ) -> dict:
        """Generate a learning material for just one subtopic (reference group)."""
        try:
            result = self.materials_service.generate_subtopic_material(
                unit_code, competency_name, subtopic_index, subtopic_title
            )
            return {"success": True, **result}
        except Exception as e:
            return {"success": False, "error": str(e)}
