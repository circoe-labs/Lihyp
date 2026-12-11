"""Répertoire de stations en Normandie : H2 sourcé + flux officiel DGCCRF.

Ce répertoire est INFORMATIF. Il ne garantit ni accès aux autocars ni
fonctionnement temps réel et ne contribue pas au solveur de ravitaillement.
Aucun prix par station n'est exposé ou introduit dans les calculs (Q19).
"""
from __future__ import annotations

from datetime import datetime, timezone
import re
from threading import Lock
from time import monotonic

import httpx

H2_SOURCE = "https://www.h2-mobile.fr/stations-hydrogene/region-normandie/"
H2_GEO_SOURCE = "https://www.h2-mobile.fr/json/json-stations-h2.php"
FUEL_SOURCE = (
    "https://data.economie.gouv.fr/explore/dataset/"
    "prix-des-carburants-en-france-flux-instantane-v2/"
)
AREA_DEPARTMENTS = {
    "normandy": frozenset({"14", "27", "50", "61", "76"}),
    "upper_normandy": frozenset({"27", "76"}),
}

FUEL_API = (
    "https://data.economie.gouv.fr/api/explore/v2.1/catalog/datasets/"
    "prix-des-carburants-en-france-flux-instantane-v2/records"
)


def h2_station(city: str, address: str, lon: float, lat: float,
               pressure: str, detail: str) -> dict:
    postal = re.search(r"\b(\d{5})\b", address)
    department = postal.group(1)[:2] if postal else None
    return {
        "id": "h2-" + city.lower().replace(" ", "-"), "name": f"H₂ · {city}",
        "city": city, "address": address, "longitude": lon, "latitude": lat,
        "department_code": department,
        "energy_codes": ["H2"], "category": "hydrogen", "pressure_bar": pressure,
        "access_reported": "public", "operational_status": "listed_open_unverified",
        "bus_compatibility": "not_confirmed", "vehicle_types_reported": ["light", "utility"],
        "source": f"https://www.h2-mobile.fr/stations-hydrogene/{detail}/",
        "coordinates_source": H2_GEO_SOURCE, "license": "Conditions de réutilisation à vérifier",
        "notice": "Station référencée, disponibilité et compatibilité autocars non confirmées",
    }


# Coordonnées reprises du GeoJSON public de h2-mobile, vérifiées pour la Normandie.
# Pressions et adresses issues des fiches de chaque station, non de mesures terrain.
NORMANDY_H2 = (
    h2_station("Rouen", "Place du Boulingrin, 76100 Rouen, France", 1.1062708,
               49.4469257, "350", "station-hydrogene-engie-76100-rouen"),
    h2_station("Bretteville-sur-Odon", "Rue Jules Védrine, 14760 Bretteville-sur-Odon, France",
               -0.432871, 49.175333, "350", "station-hydrogene-bretteville-sur-odon"),
    h2_station("Pont-l'Évêque", "Rue Georges Clemenceau, 14130 Pont-l'Évêque, France",
               0.197782, 49.287721, "350", "station-hydrogene-14130-pont-eveque"),
    h2_station("Val-de-Reuil", "Avenue des Métiers, 27100 Val-de-Reuil, France",
               1.175825, 49.25321, "350", "station-hydrogene-27100-val-de-reuil"),
    h2_station("Douains", "Avenue du Capitaine de Vandières, 27120 Douains, France",
               1.425762, 49.065525, "350", "station-hydrogene-douains-27120"),
    h2_station("Le Vieil-Évreux", "Rue Maryse Bastié, 27930 Le Vieil-Évreux, France",
               1.182344, 49.009496, "350 / 700", "station-hydrogene-vieil-evreux"),
    h2_station("Lillebonne", "Rue de Bossaye, 76170 Lillebonne, France",
               0.531731, 49.515098, "350", "station-hydrogene-76170-lillebonne"),
)


def _coordinate(value):
    """DGCCRF diffuse latitude / longitude en cent-millièmes de degré."""
    if isinstance(value, bool) or value is None:
        raise ValueError("missing coordinate")
    number = float(value)
    return number / 100000 if abs(number) > 180 else number


def normalize_fuel_station(record: dict, *, area: str = "normandy") -> dict | None:
    """Ne pas laisser une station hors Normandie fuiter depuis une réponse externe."""
    if area not in AREA_DEPARTMENTS:
        raise ValueError("Unknown station area")
    department = str(record.get("code_departement", ""))
    if department not in AREA_DEPARTMENTS[area]:
        return None
    try:
        lat = _coordinate(record["latitude"])
        lon = _coordinate(record["longitude"])
    except (KeyError, ValueError, TypeError):
        return None
    if not (48.1 <= lat <= 50.2 and -2.0 <= lon <= 2.1):
        return None
    fuels = record.get("carburants_disponibles")
    if not isinstance(fuels, list):
        fuels = []
    # Les prix par point de vente ne sont *jamais* retournés (Q19).
    fuels = [str(f) for f in fuels if str(f) in
             {"Gazole", "SP95", "SP98", "E10", "E85", "GPLc"}]
    address = ", ".join(str(x) for x in (
        record.get("adresse"), record.get("cp"), record.get("ville")) if x)
    name = str(record.get("ville") or "Station-service")
    services = record.get("services_service") or []
    if not isinstance(services, list):
        services = []
    services = [str(service) for service in services if isinstance(service, str)][:16]
    last_updated = max((str(record.get(f"{fuel}_maj")) for fuel in
                        ("gazole", "sp95", "sp98", "e10", "e85", "gplc")
                        if record.get(f"{fuel}_maj")), default=None)
    return {
        "id": f"fuel-{record.get('id')}", "name": f"Station-service · {name}",
        "city": name, "address": address + ", France", "longitude": lon,
        "department_code": department, "source_updated_at": last_updated,
        "fuel_services": services,
        "automatic_24h_reported": record.get("horaires_automate_24_24") == "Oui",
        "latitude": lat, "category": "fuel", "energy_codes": fuels,
        "access_reported": "published", "operational_status": "listed_unverified",
        "bus_compatibility": "not_confirmed",
        "heavy_vehicle_lane_reported": "Piste poids lourds" in services,
        "source": FUEL_SOURCE, "license": "Licence Ouverte v2.0 (Etalab)",
        "notice": "Référencé par la DGCCRF ; horaires et accès autocar à vérifier",
    }


class FuelStationDirectory:
    """Pagination serveur et cache court, sans tarifs individuels exposés."""
    def __init__(self, client: httpx.Client | None = None, cache_seconds: int = 900):
        self.client = client or httpx.Client(timeout=12, follow_redirects=False)
        self.cache_seconds = cache_seconds
        self._cache: dict[tuple[str, int, int], tuple[float, dict]] = {}
        self._lock = Lock()

    def page(self, offset: int = 0, limit: int = 100, area: str = "normandy") -> dict:
        if offset < 0 or offset > 10000 or not 1 <= limit <= 100:
            raise ValueError("Invalid pagination")
        if area not in AREA_DEPARTMENTS:
            raise ValueError("Unknown station area")
        key = area, offset, limit
        with self._lock:
            cached = self._cache.get(key)
            if cached and cached[0] > monotonic():
                return cached[1]
        result = {
            "stations": [], "total": 0, "offset": offset, "limit": limit,
            "area": area,
            "has_more": False, "source": FUEL_SOURCE,
            "retrieved_at": datetime.now(timezone.utc).isoformat(),
            "unavailable": False,
        }
        try:
            where = ('code_departement="27" OR code_departement="76"'
                     if area == "upper_normandy" else 'region="Normandie"')
            response = self.client.get(FUEL_API, params={
                "where": where, "limit": limit, "offset": offset,
                "order_by": "id",
            })
            response.raise_for_status()
            body = response.json()
            rows = body["results"]
            if not isinstance(rows, list):
                raise ValueError("Invalid station payload")
            result["stations"] = [item for row in rows
                                  if (item := normalize_fuel_station(row, area=area)) is not None]
            result["total"] = int(body.get("total_count", 0))
            result["has_more"] = offset + limit < result["total"]
        except (httpx.HTTPError, KeyError, ValueError, TypeError):
            # Une panne de source externe ne doit ni effacer le répertoire H2 ni
            # exposer le corps brut de réponse à un utilisateur.
            result["unavailable"] = True
        with self._lock:
            self._cache[key] = monotonic() + (60 if result["unavailable"] else self.cache_seconds), result
        return result


GNV_SOURCE = "https://reseaux-energies-rte.opendatasoft.com/explore/dataset/stations-gnv/"
GNV_API = "https://reseaux-energies-rte.opendatasoft.com/api/explore/v2.1/catalog/datasets/stations-gnv/records"


def normalize_gnv_station(row, area):
    postal = str(row.get("code_postal") or row.get("cp") or "")
    if postal[:2] not in AREA_DEPARTMENTS[area]:
        return None
    if str(row.get("statut", "")).lower() != "ouverte":
        return None
    codes = [code for field, code in (("gnl", "GNL"), ("gnc", "GNC"), ("biognc", "BIOGNV"))
             if str(row.get(field, "")).lower() == "oui"]
    try:
        lat, lon = float(row["latitude"]), float(row["longitude"])
    except (KeyError, ValueError, TypeError):
        return None
    if not codes or not (48.1 <= lat <= 50.2 and -2 <= lon <= 2.1):
        return None
    city = str(row.get("commune") or "")
    name = str(row.get("exploitant") or "Station GNV")
    return {"id": f"gnv-{lat}-{lon}", "name": name + " · " + city,
            "city": city, "address": ", ".join(str(x) for x in (row.get("rue"), postal, city) if x),
            "latitude": lat, "longitude": lon, "energy_codes": codes, "category": "alternative",
            "department_code": postal[:2], "heavy_vehicle_lane_reported":
                str(row.get("acces_pl", "")).lower() == "oui",
            "bus_compatibility": "not_confirmed", "source": GNV_SOURCE,
            "operational_status": "listed_unverified", "license": "Licence Ouverte v2.0"}


class AlternativeStationDirectory:
    def __init__(self):
        self.client = httpx.Client(timeout=8)
        self.cache = {}
        self.lock = Lock()

    def page(self, area):
        with self.lock:
            cached = self.cache.get(area)
            if cached and cached[0] > monotonic():
                return cached[1]
            stations = []
            warning = "Recharge électrique poids lourds : annuaire manuel uniquement ; accès à vérifier."
            failed = False
            try:
                for offset in range(0, 1000, 100):
                    r = self.client.get(GNV_API, params={"limit": 100, "offset": offset,
                                                         "where": 'region="Normandie"'})
                    r.raise_for_status()
                    rows = r.json()["results"]
                    stations.extend(s for row in rows if (s := normalize_gnv_station(row, area)))
                    if len(rows) < 100:
                        break
            except (httpx.HTTPError, KeyError, ValueError, TypeError):
                failed = True
                warning += " Flux GNV indisponible ou incomplet."
            result = {"stations": list({s["id"]: s for s in stations}.values()), "warning": warning, "unavailable": failed}
            self.cache[area] = (monotonic() + (60 if failed else 900), result)
            return result


# User-provided station addresses; coordinates independently sourced where available.
# Missing coordinates deliberately remain null, never substituted with town centres.
def electric_station(key, name, address, department, lat, lon, source, coordinate_source=None, power=None, heavy=False):
    return {"id": "electric-" + key, "name": name, "address": address,
            "department_code": department, "latitude": lat, "longitude": lon,
            "category": "alternative", "energy_codes": ["ELECTRIC"],
            "source": source, "coordinates_source": coordinate_source,
            "max_power_kw": power, "heavy_vehicle_lane_reported": heavy,
            "bus_compatibility": "not_confirmed", "operational_status": "listed_unverified"}


NORMANDY_ELECTRIC = (
    electric_station("milence-caen", "Milence – Hub Caen", "4 Rue Joséphine Baker, 14120 Mondeville", "14",
                     None, None, "https://milence.com/location/mondeville/", power=400, heavy=True),
    electric_station("oreve-caen", "Oreve – Caen Est", "5 Rue Becquerel, 14120 Mondeville", "14",
                     None, None, "https://oreve.com/", heavy=True),
    electric_station("milence-rouen", "Milence – Hub Rouen", "ZAC Ecoparc 2, 251 Allée de la Fosse Moret, 27400 Heudebouville", "27",
                     49.194535, 1.225210, "https://milence.com/location/heudebouville/",
                     "https://www.stationscarburants.fr/borne-electrique/station/milence-charging-hub-heudebouville-heudebouville-27/", 400, True),
    electric_station("zunder-nonancourt", "Zunder – Nonancourt", "D53, 27320 La Madeleine-de-Nonancourt", "27",
                     48.7800233, 1.2051207, "https://www.zunder.com/fr/station-de-recharge-ultra-rapide-zunder-vl-pl-a-nonancourt-eure/",
                     "https://openchargemap.org/poi/details/480762", 400, True),
    electric_station("zunder-a28", "Zunder – Aire de Risle-et-Charentonne (A28)", "Autoroute A28, 27300 Courbépine", "27",
                     49.1386279, 0.5787315, "https://www.zunder.com/fr/station-de-recharge-ultra-rapide-zunder-pour-vl-et-pl-sur-laire-de-risle-et-charentonne-a28/",
                     "https://openchargemap.org/poi/details/487294", heavy=True),
    electric_station("yaway-bretteville", "YAWAY Connect – Bretteville-sur-Odon", "60 Rue Philippe Livry-Level, 14760 Bretteville-sur-Odon", "14",
                     49.173714, -0.435742, "https://yaway-recharge.eu/mise-en-service-de-notre-station-yaway-connect-a-bretteville-sur-odon/",
                     "https://www.stationscarburants.fr/borne-electrique/station/bretteville-sur-odon-bretteville-sur-odon-14/", 300),
    electric_station("yaway-pont", "YAWAY Connect – Pont-l'Évêque", "Parc d'Activité du Grieu, 2 Rue Marie Curie, 14130 Pont-l'Évêque", "14",
                     49.2857, 0.205426, "https://yaway-recharge.eu/yaway-connect-pont-leveque-normandie/",
                     "https://missionfranceguichet.fr/en/transport-mobility-commune-pont-l-eveque-14", 300),
    electric_station("zunder-fleury", "Zunder – Fleury", "La Maison Neuve, 50800 Fleury", "50",
                     48.841977, -1.251014, "https://www.zunder.com/fr/station-de-recharge-ultra-rapide-zunder-a-fleury/",
                     "https://odre.opendatasoft.com/explore/dataset/bornes-irve/", 400),
    electric_station("zunder-periers", "Zunder – Périers", "1 Rue de Bastogne, 50190 Périers", "50",
                     None, None, "https://www.applivoiture.fr/bornes-recharge-electrique/saint-andre-de-bohon-50500"),
)
