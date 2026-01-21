import math
from typing import Any, Dict, List, Optional

from tau2.environment.toolkit import ToolKitBase, ToolType, is_tool
from tau2.domains.multiwoz.data_model import MultiWOZDB


class GeoTools(ToolKitBase):
    """Geo tools for the MultiWOZ domain."""

    db: MultiWOZDB

    def _geo_collect_places(self) -> List[Dict[str, Any]]:
        places: List[Dict[str, Any]] = []
        for hotel in self.db.hotels:
            places.append(
                {
                    "id": str(hotel.id),
                    "name": hotel.name,
                    "location": hotel.location,
                    "category": "hotel",
                    "address": hotel.address,
                    "postcode": hotel.postcode,
                    "area": hotel.area,
                }
            )
        for rest in self.db.restaurants:
            places.append(
                {
                    "id": str(rest.id),
                    "name": rest.name,
                    "location": rest.location,
                    "category": "restaurant",
                    "address": rest.address,
                    "postcode": rest.postcode,
                    "area": rest.area,
                }
            )
        for attr in self.db.attractions:
            places.append(
                {
                    "id": str(attr.id),
                    "name": attr.name,
                    "location": attr.location,
                    "category": "attraction",
                    "address": attr.address,
                    "postcode": attr.postcode,
                    "area": attr.area,
                }
            )
        for hosp in self.db.hospitals:
            places.append(
                {
                    "id": str(hosp.id),
                    "name": getattr(hosp, "department", None) or "hospital",
                    "location": getattr(hosp, "location", None),
                    "category": "hospital",
                    "address": getattr(hosp, "address", None),
                    "postcode": getattr(hosp, "postcode", None),
                    "area": None,
                }
            )
        for police in self.db.police:
            places.append(
                {
                    "id": str(police.id),
                    "name": police.name,
                    "location": police.location,
                    "category": "police",
                    "address": police.address,
                    "postcode": police.postcode,
                    "area": None,
                }
            )
        return places

    def _geo_resolve_place(self, place_id_or_name: str) -> Dict[str, Any]:
        candidates = self._geo_collect_places()
        target = str(place_id_or_name).lower()

        for item in candidates:
            if item["id"].lower() == target:
                if not item.get("location"):
                    raise ValueError(f"Location missing for place {place_id_or_name}")
                return item

        matches = [
            item
            for item in candidates
            if item["name"] and item["name"].lower() == target
        ]
        if len(matches) == 1:
            if not matches[0].get("location"):
                raise ValueError(f"Location missing for place {place_id_or_name}")
            return matches[0]
        if len(matches) > 1:
            raise ValueError(f"Place name '{place_id_or_name}' is not unique")
        raise ValueError(f"Place {place_id_or_name} not found")

    def _haversine_km(self, lat1: float, lon1: float, lat2: float, lon2: float) -> float:
        radius_km = 6371.0
        phi1 = math.radians(lat1)
        phi2 = math.radians(lat2)
        delta_phi = math.radians(lat2 - lat1)
        delta_lambda = math.radians(lon2 - lon1)
        a = (
            math.sin(delta_phi / 2) ** 2
            + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2) ** 2
        )
        c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
        return radius_km * c

    @is_tool(ToolType.READ)
    def geo_distance(self, place_id_a: str, place_id_b: str) -> Dict[str, Any]:
        """
        Compute distance (km) between two places by id or unique name.

        Args:
            place_id_a: Place id or unique name.
            place_id_b: Place id or unique name.

        Returns:
            A dict containing place summaries and the distance in km.

        Raises:
            ValueError: If a place cannot be resolved or lacks coordinates.
        """
        place_a = self._geo_resolve_place(place_id_a)
        place_b = self._geo_resolve_place(place_id_b)
        lat1, lon1 = place_a["location"]
        lat2, lon2 = place_b["location"]
        distance_km = round(self._haversine_km(lat1, lon1, lat2, lon2), 2)
        return {
            "place_a": {
                "id": place_a["id"],
                "name": place_a["name"],
                "category": place_a["category"],
            },
            "place_b": {
                "id": place_b["id"],
                "name": place_b["name"],
                "category": place_b["category"],
            },
            "distance_km": distance_km,
        }

    @is_tool(ToolType.READ)
    def geo_nearby(
        self,
        place_id: str,
        category: str,
        max_k: int = 5,
        max_distance_km: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        """
        Find nearby places within a category.

        Args:
            place_id: Origin place id or unique name.
            category: Category to search (hotel/restaurant/attraction/taxi/hospital/police).
            max_k: Maximum number of results.
            max_distance_km: Optional maximum distance filter.

        Returns:
            A list of nearby places sorted by distance.

        Raises:
            ValueError: If inputs are invalid or locations are missing.
        """
        origin = self._geo_resolve_place(place_id)
        if max_k <= 0:
            raise ValueError("max_k must be a positive integer")
        if max_distance_km is not None and float(max_distance_km) <= 0:
            raise ValueError("max_distance_km must be a positive number")
        category = category.lower()

        results: List[Dict[str, Any]] = []
        for candidate in self._geo_collect_places():
            if candidate["id"] == origin["id"]:
                continue
            if candidate["category"] != category:
                continue
            if not candidate.get("location"):
                continue
            lat1, lon1 = origin["location"]
            lat2, lon2 = candidate["location"]
            distance_km = round(self._haversine_km(lat1, lon1, lat2, lon2), 2)
            if max_distance_km is not None and distance_km > float(max_distance_km):
                continue
            results.append(
                {
                    "id": candidate["id"],
                    "name": candidate["name"],
                    "category": candidate["category"],
                    "distance_km": distance_km,
                }
            )

        results.sort(key=lambda item: item["distance_km"])
        return results[: int(max_k)]
