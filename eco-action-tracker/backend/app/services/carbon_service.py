import os
import logging
from pathlib import Path
from typing import Dict, Any

import requests

# basic logger
logger = logging.getLogger("carbon_service")
if not logger.handlers:
    h = logging.StreamHandler()
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(h)
logger.setLevel(logging.INFO)

CARBON_INTERFACE_URL = "https://www.carboninterface.com/api/v1/estimates"

# fallback emission factors (kg CO2 per unit)
_FALLBACK_FACTORS = {
    "Rode a Bike": {"per_km": -0.05},
    "Planted a Tree": {"per_tree": -21.77},
    "Used a Reusable Bag": {"per_bag": -0.01},
    "Recycled Plastic": {"per_item": -0.2},
}


def _approximate_estimate(action_name: str, quantity: float, reason: str = "") -> Dict[str, Any]:
    action = _FALLBACK_FACTORS.get(action_name, {})
    co2 = 0.0
    detail = {}
    if action_name == "Rode a Bike":
        per = action.get("per_km", -0.05)
        co2 = per * quantity
        detail = {"unit": "km", "factor_kg_co2_per_unit": per}
    elif action_name == "Planted a Tree":
        per = action.get("per_tree", -21.77)
        co2 = per * quantity
        detail = {"unit": "tree", "factor_kg_co2_per_unit": per}
    elif action_name == "Used a Reusable Bag":
        per = action.get("per_bag", -0.01)
        co2 = per * quantity
        detail = {"unit": "bag", "factor_kg_co2_per_unit": per}
    elif action_name == "Recycled Plastic":
        per = action.get("per_item", -0.2)
        co2 = per * quantity
        detail = {"unit": "item", "factor_kg_co2_per_unit": per}
    else:
        detail = {"note": "no fallback factor for this action"}

    if reason:
        detail["fallback_reason"] = reason

    return {"co2_kg": round(co2, 4), "source": "approximate-local", "detail": detail}


def _build_payload(action_name: str, quantity: float) -> Dict[str, Any]:
    if action_name == "Rode a Bike":
        return {"type": "distance", "distance": {"value": float(quantity), "unit": "km"}, "transport_method": "bicycle"}
    if action_name == "Recycled Plastic":
        return {"type": "waste", "quantity": float(quantity)}
    if action_name == "Used a Reusable Bag":
        return {"type": "misc", "quantity": float(quantity)}
    if action_name == "Planted a Tree":
        return {"type": "tree_planting", "quantity": float(quantity)}
    return {"type": "misc", "quantity": float(quantity)}


def _parse_provider_response(data: Any):
    if not isinstance(data, dict):
        return None
    d = data.get("data") if "data" in data else data
    if isinstance(d, dict):
        attrs = d.get("attributes") if "attributes" in d else d
        if isinstance(attrs, dict):
            if "carbon_kg" in attrs:
                return float(attrs["carbon_kg"])
            if "carbon_mt" in attrs:
                return float(attrs["carbon_mt"]) * 1000.0
            if "carbon_g" in attrs:
                return float(attrs["carbon_g"]) / 1000.0
    for key in ("carbon_kg", "carbon_mt", "carbon_g"):
        if key in data:
            val = float(data[key])
            if key == "carbon_mt":
                return val * 1000.0
            if key == "carbon_g":
                return val / 1000.0
            return val
    return None


def estimate_emissions(action_name: str, quantity: float) -> Dict[str, Any]:
    """
    Attempts to call Carbon Interface when CARBON_INTERFACE_API_KEY is present.
    Falls back to local estimate on any failure.
    """
    key = os.getenv("CARBON_INTERFACE_API_KEY")
    if not key:
        logger.debug("No API key, using fallback estimate")
        return _approximate_estimate(action_name, quantity, reason="no_api_key")

    payload = _build_payload(action_name, quantity)
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    try:
        logger.debug("Requesting carbon estimate", extra={"payload": payload})
        resp = requests.post(CARBON_INTERFACE_URL, json=payload, headers=headers, timeout=10.0)
        resp.raise_for_status()
        data = resp.json()
        kg = _parse_provider_response(data)
        if kg is None:
            logger.warning("Provider returned unexpected shape, falling back", extra={"response": data})
            return _approximate_estimate(action_name, quantity, reason="unexpected_provider_response")
        return {"co2_kg": round(kg, 4), "source": "carbon-interface", "detail": {"raw": data}}
    except requests.HTTPError as e:
        logger.exception("HTTP error calling carbon provider", exc_info=e)
        return _approximate_estimate(action_name, quantity, reason=f"http_error: {e}")
    except requests.RequestException as e:
        logger.exception("Request error calling carbon provider", exc_info=e)
        return _approximate_estimate(action_name, quantity, reason=f"request_exception: {e}")
    except Exception as e:
        logger.exception("Unexpected error in carbon estimate", exc_info=e)
        return _approximate_estimate(action_name, quantity, reason=f"unexpected: {e}")
