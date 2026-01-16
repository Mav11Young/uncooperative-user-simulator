from typing import Any, Dict, List, Optional

from tau2.environment.toolkit import ToolKitBase, ToolType, is_tool
from tau2.domains.multiwoz.data_model import MultiWOZDB, Hospital, Police


class PublicServiceTools(ToolKitBase):
    """Public service tools for the MultiWOZ domain."""

    db: MultiWOZDB

    def _normalize_text(self, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        return str(value).strip().lower()

    def _normalize_phone(self, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        return str(value).replace(" ", "").strip().lower()

    def _resolve_hospital_id(self, hospital_id_or_name: str) -> str:
        for hosp in self.db.hospitals:
            if str(hosp.id).lower() == str(hospital_id_or_name).lower():
                return str(hosp.id)
        matches = [
            hosp
            for hosp in self.db.hospitals
            if (hosp.department or "").lower() == str(hospital_id_or_name).lower()
        ]
        if len(matches) == 1:
            return str(matches[0].id)
        if len(matches) > 1:
            raise ValueError(f"Hospital name '{hospital_id_or_name}' is not unique")
        raise ValueError(f"Hospital {hospital_id_or_name} not found")

    def _get_hospital(self, hospital_id: str) -> Hospital:
        resolved_id = self._resolve_hospital_id(hospital_id)
        for hosp in self.db.hospitals:
            if str(hosp.id) == resolved_id:
                return hosp
        raise ValueError(f"Hospital {hospital_id} not found")

    def _resolve_police_id(self, police_id_or_name: str) -> str:
        for police in self.db.police:
            if str(police.id).lower() == str(police_id_or_name).lower():
                return str(police.id)
        matches = [
            police
            for police in self.db.police
            if (police.name or "").lower() == str(police_id_or_name).lower()
        ]
        if len(matches) == 1:
            return str(matches[0].id)
        if len(matches) > 1:
            raise ValueError(f"Police name '{police_id_or_name}' is not unique")
        raise ValueError(f"Police {police_id_or_name} not found")

    def _get_police(self, police_id: str) -> Police:
        resolved_id = self._resolve_police_id(police_id)
        for police in self.db.police:
            if str(police.id) == resolved_id:
                return police
        raise ValueError(f"Police {police_id} not found")

    @is_tool(ToolType.READ)
    def hospital_search(
        self,
        hospital_id: Optional[str] = None,
        department: Optional[str] = None,
        phone: Optional[str] = None,
        address: Optional[str] = None,
        postcode: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Search hospitals by static filters."""
        results = []
        for hosp in self.db.hospitals:
            if hospital_id and str(hosp.id).lower() != str(hospital_id).lower():
                continue
            if department and (hosp.department or "").lower() != department.lower():
                continue
            if phone and self._normalize_phone(hosp.phone) != self._normalize_phone(phone):
                continue
            if address and (hosp.address or "").lower() != address.lower():
                continue
            if postcode and self._normalize_text(hosp.postcode) != self._normalize_text(postcode):
                continue
            results.append(hosp.model_dump())
        return results

    @is_tool(ToolType.READ)
    def hospital_get_details(self, hospital_id: str) -> Dict[str, Any]:
        """Get hospital details by id or unique department."""
        return self._get_hospital(hospital_id).model_dump()

    @is_tool(ToolType.READ)
    def police_search(
        self,
        police_id: Optional[str] = None,
        name: Optional[str] = None,
        phone: Optional[str] = None,
        address: Optional[str] = None,
        postcode: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Search police stations by static filters."""
        results = []
        for police in self.db.police:
            if police_id and str(police.id).lower() != str(police_id).lower():
                continue
            if name and (police.name or "").lower() != name.lower():
                continue
            if phone and self._normalize_phone(police.phone) != self._normalize_phone(phone):
                continue
            if address and (police.address or "").lower() != address.lower():
                continue
            if postcode and self._normalize_text(police.postcode) != self._normalize_text(postcode):
                continue
            results.append(police.model_dump())
        return results

    @is_tool(ToolType.READ)
    def police_get_details(self, police_id: str) -> Dict[str, Any]:
        """Get police details by id or unique name."""
        return self._get_police(police_id).model_dump()
