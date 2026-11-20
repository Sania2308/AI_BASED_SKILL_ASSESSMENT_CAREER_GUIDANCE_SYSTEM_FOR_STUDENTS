import math
import hashlib
from datetime import datetime

# ==============================================================================
# SkillGuide Verified Academic Institutions Geocoding Catalog
# Authentic geographical coordinates for premier engineering institutions across India
# ==============================================================================
VERIFIED_INSTITUTIONS = [
    # Bengaluru & Karnataka Tech Hub
    {
        "id": "iisc_blr",
        "name": "Indian Institute of Science (IISc)",
        "campus": "Main Campus, Malleshwaram",
        "city": "Bengaluru",
        "state": "Karnataka",
        "lat": 13.0219,
        "lng": 77.5671,
        "aliases": ["iisc", "iisc bangalore", "indian institute of science"]
    },
    {
        "id": "rvce_blr",
        "name": "RV College of Engineering (RVCE)",
        "campus": "Mysuru Road Campus",
        "city": "Bengaluru",
        "state": "Karnataka",
        "lat": 12.9237,
        "lng": 77.4987,
        "aliases": ["rvce", "rv college", "r.v. college of engineering"]
    },
    {
        "id": "pes_blr",
        "name": "PES University",
        "campus": "Ring Road Campus, Banashankari",
        "city": "Bengaluru",
        "state": "Karnataka",
        "lat": 12.9344,
        "lng": 77.5345,
        "aliases": ["pes", "pes university", "pesit", "pesit bangalore"]
    },
    {
        "id": "bmsce_blr",
        "name": "BMS College of Engineering (BMSCE)",
        "campus": "Bull Temple Road, Basavanagudi",
        "city": "Bengaluru",
        "state": "Karnataka",
        "lat": 12.9410,
        "lng": 77.5655,
        "aliases": ["bms", "bmsce", "b.m.s. college of engineering"]
    },
    {
        "id": "iiitb_blr",
        "name": "IIIT Bangalore (IIIT-B)",
        "campus": "Electronics City Phase 1",
        "city": "Bengaluru",
        "state": "Karnataka",
        "lat": 12.8407,
        "lng": 77.6638,
        "aliases": ["iiitb", "iiit bangalore", "iiit-b"]
    },
    {
        "id": "msrit_blr",
        "name": "Ramaiah Institute of Technology (MSRIT)",
        "campus": "Mathikere Campus",
        "city": "Bengaluru",
        "state": "Karnataka",
        "lat": 13.0308,
        "lng": 77.5649,
        "aliases": ["msrit", "ramaiah", "ramaiah institute of technology"]
    },
    {
        "id": "bu_blr",
        "name": "Bangalore University",
        "campus": "Jnana Bharathi Campus",
        "city": "Bengaluru",
        "state": "Karnataka",
        "lat": 12.9463,
        "lng": 77.5083,
        "aliases": ["bangalore university", "bu", "jnana bharathi"]
    },
    {
        "id": "dsce_blr",
        "name": "Dayananda Sagar College of Engineering (DSCE)",
        "campus": "Kumaraswamy Layout",
        "city": "Bengaluru",
        "state": "Karnataka",
        "lat": 12.9081,
        "lng": 77.5665,
        "aliases": ["dsce", "dayananda sagar"]
    },
    {
        "id": "nhce_blr",
        "name": "New Horizon College of Engineering",
        "campus": "Outer Ring Road, Marathahalli",
        "city": "Bengaluru",
        "state": "Karnataka",
        "lat": 12.9340,
        "lng": 77.6930,
        "aliases": ["nhce", "new horizon"]
    },
    {
        "id": "christ_blr",
        "name": "Christ (Deemed to be University)",
        "campus": "Hosur Road Central Campus",
        "city": "Bengaluru",
        "state": "Karnataka",
        "lat": 12.9343,
        "lng": 77.6060,
        "aliases": ["christ", "christ university"]
    },
    {
        "id": "nitk_mgl",
        "name": "National Institute of Technology Karnataka (NITK)",
        "campus": "Surathkal Campus",
        "city": "Mangaluru",
        "state": "Karnataka",
        "lat": 13.0108,
        "lng": 74.7925,
        "aliases": ["nitk", "nit surathkal"]
    },
    {
        "id": "mit_mpl",
        "name": "Manipal Institute of Technology (MIT)",
        "campus": "MAHE Campus, Manipal",
        "city": "Manipal",
        "state": "Karnataka",
        "lat": 13.3525,
        "lng": 74.7928,
        "aliases": ["mit manipal", "manipal institute of technology", "mahe"]
    },

    # Hyderabad & Telangana Tech Hub
    {
        "id": "iiith_hyd",
        "name": "IIIT Hyderabad (IIIT-H)",
        "campus": "Gachibowli Tech Corridor",
        "city": "Hyderabad",
        "state": "Telangana",
        "lat": 17.4455,
        "lng": 78.3489,
        "aliases": ["iiith", "iiit hyderabad", "iiit-h"]
    },
    {
        "id": "iith_hyd",
        "name": "IIT Hyderabad (IIT-H)",
        "campus": "Kandi Campus, Sangareddy",
        "city": "Hyderabad",
        "state": "Telangana",
        "lat": 17.5947,
        "lng": 78.1230,
        "aliases": ["iith", "iit hyderabad"]
    },
    {
        "id": "ou_hyd",
        "name": "Osmania University College of Engineering",
        "campus": "Amberpet Campus",
        "city": "Hyderabad",
        "state": "Telangana",
        "lat": 17.4101,
        "lng": 78.5273,
        "aliases": ["osmania", "osmania university", "ouce"]
    },

    # Chennai & Tamil Nadu Tech Hub
    {
        "id": "iitm_che",
        "name": "IIT Madras (IIT-M)",
        "campus": "Sardar Patel Road, Adyar",
        "city": "Chennai",
        "state": "Tamil Nadu",
        "lat": 12.9915,
        "lng": 80.2337,
        "aliases": ["iitm", "iit madras", "iit chennai"]
    },
    {
        "id": "ceg_che",
        "name": "College of Engineering, Guindy (Anna University)",
        "campus": "Guindy Main Campus",
        "city": "Chennai",
        "state": "Tamil Nadu",
        "lat": 13.0109,
        "lng": 80.2354,
        "aliases": ["ceg", "anna university", "guindy engineering"]
    },

    # Mumbai & Maharashtra Tech Hub
    {
        "id": "iitb_mum",
        "name": "IIT Bombay (IIT-B)",
        "campus": "Powai Campus",
        "city": "Mumbai",
        "state": "Maharashtra",
        "lat": 19.1334,
        "lng": 72.9133,
        "aliases": ["iitb", "iit bombay", "iit mumbai"]
    },
    {
        "id": "vjti_mum",
        "name": "Veermata Jijabai Technological Institute (VJTI)",
        "campus": "Matunga Campus",
        "city": "Mumbai",
        "state": "Maharashtra",
        "lat": 19.0222,
        "lng": 72.8561,
        "aliases": ["vjti", "vjti mumbai"]
    },
    {
        "id": "coep_pun",
        "name": "COEP Technological University",
        "campus": "Shivajinagar Campus",
        "city": "Pune",
        "state": "Maharashtra",
        "lat": 18.5293,
        "lng": 73.8565,
        "aliases": ["coep", "college of engineering pune"]
    },
    {
        "id": "pict_pun",
        "name": "Pune Institute of Computer Technology (PICT)",
        "campus": "Dhankawadi Campus",
        "city": "Pune",
        "state": "Maharashtra",
        "lat": 18.4575,
        "lng": 73.8508,
        "aliases": ["pict", "pict pune"]
    },

    # Delhi NCR Tech Hub
    {
        "id": "iitd_del",
        "name": "IIT Delhi (IIT-D)",
        "campus": "Hauz Khas Campus",
        "city": "Delhi NCR",
        "state": "Delhi",
        "lat": 28.5450,
        "lng": 77.1926,
        "aliases": ["iitd", "iit delhi"]
    },
    {
        "id": "dtu_del",
        "name": "Delhi Technological University (DTU)",
        "campus": "Shahbad Daulatpur, Bawana Road",
        "city": "Delhi NCR",
        "state": "Delhi",
        "lat": 28.7501,
        "lng": 77.1177,
        "aliases": ["dtu", "delhi technological university", "dce"]
    },

    # Eastern & Southern Hubs
    {
        "id": "ju_kol",
        "name": "Jadavpur University",
        "campus": "Jadavpur Campus, Kolkata",
        "city": "Kolkata",
        "state": "West Bengal",
        "lat": 22.4989,
        "lng": 88.3719,
        "aliases": ["jadavpur", "jadavpur university"]
    },
    {
        "id": "cusat_koc",
        "name": "Cochin University of Science and Technology (CUSAT)",
        "campus": "Thrikkakara Campus",
        "city": "Kochi",
        "state": "Kerala",
        "lat": 10.0435,
        "lng": 76.3243,
        "aliases": ["cusat", "cochin university"]
    }
]

# Verified Indian Tech Hub City Centroids (authentic coordinates)
VERIFIED_CITIES = {
    "Bengaluru": {"lat": 12.9716, "lng": 77.5946, "state": "Karnataka"},
    "Hyderabad": {"lat": 17.3850, "lng": 78.4867, "state": "Telangana"},
    "Chennai": {"lat": 13.0827, "lng": 80.2707, "state": "Tamil Nadu"},
    "Mumbai": {"lat": 19.0760, "lng": 72.8777, "state": "Maharashtra"},
    "Pune": {"lat": 18.5204, "lng": 73.8567, "state": "Maharashtra"},
    "Delhi NCR": {"lat": 28.6139, "lng": 77.2090, "state": "Delhi"},
    "Kolkata": {"lat": 22.5726, "lng": 88.3639, "state": "West Bengal"},
    "Kochi": {"lat": 9.9312, "lng": 76.2673, "state": "Kerala"},
    "Mangaluru": {"lat": 12.9141, "lng": 74.8560, "state": "Karnataka"},
    "Manipal": {"lat": 13.3525, "lng": 74.7928, "state": "Karnataka"},
    "Coimbatore": {"lat": 11.0168, "lng": 76.9558, "state": "Tamil Nadu"}
}

# Bengaluru default fallback center
BENGALURU_CENTER = {"lat": 12.9716, "lng": 77.5946}

# Real campus zones for Bengaluru (used for backward compatibility with existing tests)
CAMPUS_ZONES = [
    {"name": "Indian Institute of Science (IISc), Bengaluru", "lat": 13.0219, "lng": 77.5671},
    {"name": "RV College of Engineering (RVCE), Bengaluru", "lat": 12.9237, "lng": 77.4987},
    {"name": "PES University, Ring Road Campus", "lat": 12.9344, "lng": 77.5345},
    {"name": "BMS College of Engineering (BMSCE)", "lat": 12.9410, "lng": 77.5655},
    {"name": "IIIT Bangalore (IIIT-B), Electronics City", "lat": 12.8407, "lng": 77.6638},
    {"name": "Ramaiah Institute of Technology (MSRIT)", "lat": 13.0308, "lng": 77.5649}
]


# ==============================================================================
# Coordinate Validation & Geocoding Calculations
# ==============================================================================

def validate_coordinates(lat, lng):
    """
    Validates geographical latitude and longitude bounds:
    - Latitude must be between -90.0 and 90.0 degrees.
    - Longitude must be between -180.0 and 180.0 degrees.
    Rejects reversed coordinates (e.g. lat > 90 or lng < -180) and invalid types.
    Returns (is_valid: bool, lat: float|None, lng: float|None).
    """
    if lat is None or lng is None:
        return False, None, None
    try:
        lat_f = float(lat)
        lng_f = float(lng)
    except (TypeError, ValueError):
        return False, None, None

    # Detect reversed coordinates:
    # If latitude is beyond [-90, 90] but within [-180, 180], coordinates are reversed
    if not (-90.0 <= lat_f <= 90.0):
        return False, None, None

    if not (-180.0 <= lng_f <= 180.0):
        return False, None, None

    # Round to 6 decimal places (~0.1m precision)
    return True, round(lat_f, 6), round(lng_f, 6)


def calculate_haversine_distance(lat1, lon1, lat2, lon2):
    """
    Calculates great-circle distance between two geographical points in kilometers
    using the Haversine spherical formula.
    """
    r = 6371.0  # Earth radius in kilometers
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)

    a = math.sin(delta_phi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2.0) ** 2
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return round(r * c, 2)


def find_nearest_institution(lat, lng, max_distance_km=45.0):
    """
    Finds the nearest verified academic institution to given coordinates within max_distance_km.
    Snaps browser GPS coordinates to the verified campus coordinates, protecting residential privacy.
    Returns the institution dict or None if no campus is within the radius.
    """
    valid, lat_f, lng_f = validate_coordinates(lat, lng)
    if not valid:
        return None

    nearest = None
    min_dist = float("inf")

    for inst in VERIFIED_INSTITUTIONS:
        dist = calculate_haversine_distance(lat_f, lng_f, inst["lat"], inst["lng"])
        if dist < min_dist and dist <= max_distance_km:
            min_dist = dist
            nearest = dict(inst)
            nearest["distance_km"] = dist

    return nearest


def find_nearest_city(lat, lng):
    """
    Finds the nearest verified city centroid to given coordinates.
    Returns (city_name, city_info, distance_km).
    """
    valid, lat_f, lng_f = validate_coordinates(lat, lng)
    if not valid:
        return "Bengaluru", VERIFIED_CITIES["Bengaluru"], 0.0

    nearest_city = "Bengaluru"
    nearest_info = VERIFIED_CITIES["Bengaluru"]
    min_dist = float("inf")

    for city_name, info in VERIFIED_CITIES.items():
        dist = calculate_haversine_distance(lat_f, lng_f, info["lat"], info["lng"])
        if dist < min_dist:
            min_dist = dist
            nearest_city = city_name
            nearest_info = info

    return nearest_city, nearest_info, min_dist


def resolve_location_to_coords(institution_str=None, city_str=None):
    """
    Resolves textual institution or city input to verified geographical coordinates.
    Matches against verified catalog aliases first, then city centroids.
    Returns: (lat, lng, matched_institution, matched_city, state) or (None, None, None, None, None).
    """
    inst_clean = (institution_str or "").strip().lower()
    city_clean = (city_str or "").strip().lower()

    # 1. Match against verified institutions
    if inst_clean:
        for inst in VERIFIED_INSTITUTIONS:
            # Exact or alias match
            if inst_clean == inst["name"].lower() or inst_clean == inst["id"]:
                return inst["lat"], inst["lng"], inst["name"], inst["city"], inst["state"]
            if any(alias in inst_clean for alias in inst["aliases"]):
                return inst["lat"], inst["lng"], inst["name"], inst["city"], inst["state"]
            if inst["name"].lower() in inst_clean:
                return inst["lat"], inst["lng"], inst["name"], inst["city"], inst["state"]

    # 2. Match against verified cities
    if city_clean:
        for city_name, info in VERIFIED_CITIES.items():
            if city_clean == city_name.lower() or city_name.lower() in city_clean or city_clean in city_name.lower():
                return info["lat"], info["lng"], None, city_name, info["state"]

    # 3. Match city from institution string if city wasn't provided
    if inst_clean:
        for city_name, info in VERIFIED_CITIES.items():
            if city_name.lower() in inst_clean:
                return info["lat"], info["lng"], None, city_name, info["state"]

    return None, None, None, None, None


def generate_safe_approximate_coords(user_id):
    """
    Deterministic campus coordinates for each student ID across verified Bengaluru campuses.
    Maintained for backward-compatibility with existing tests.
    Returns (lat, lng, campus_name) with real verified coordinates.
    """
    zone_idx = (int(user_id) - 1) % len(CAMPUS_ZONES)
    zone = CAMPUS_ZONES[zone_idx]
    return zone["lat"], zone["lng"], zone["name"]


# ==============================================================================
# Database Location Persistence & Querying
# ==============================================================================

def update_student_location(db_conn, user_id, institution="", city="", state="",
                            lat=None, lng=None, location_share_mode="institution"):
    """
    Updates a student's voluntary geographical location with rigorous validation.
    
    Privacy Enforcement:
    - If browser GPS coordinates are provided, snaps to the nearest verified campus
      or city centroid so precise residential addresses are never exposed publicly.
    - Validates latitude (-90 to 90) and longitude (-180 to 180).
    - Enforces share modes: 'institution' (public campus marker), 'city' (city center),
      or 'none' (private/hidden from public map).
    """
    institution = (institution or "").strip()[:150]
    city = (city or "").strip()[:100]
    state = (state or "").strip()[:100]
    location_share_mode = location_share_mode if location_share_mode in ("institution", "city", "none") else "institution"

    cur = db_conn.cursor()
    cur.execute("SELECT institution, city, state, latitude, longitude, location_share_mode FROM users WHERE id = ?", (user_id,))
    existing_user = cur.fetchone()

    final_lat = None
    final_lng = None

    if existing_user:
        if not institution and "institution" in existing_user.keys() and existing_user["institution"]:
            institution = existing_user["institution"]
        if not city and "city" in existing_user.keys() and existing_user["city"]:
            city = existing_user["city"]
        if not state and "state" in existing_user.keys() and existing_user["state"]:
            state = existing_user["state"]
        if lat is None and "latitude" in existing_user.keys() and existing_user["latitude"] is not None:
            final_lat = existing_user["latitude"]
        if lng is None and "longitude" in existing_user.keys() and existing_user["longitude"] is not None:
            final_lng = existing_user["longitude"]

    # Step 1: If raw coordinates provided, validate them
    if lat is not None and lng is not None:
        valid, lat_f, lng_f = validate_coordinates(lat, lng)
        if not valid:
            raise ValueError(f"Invalid geographical coordinates: latitude={lat}, longitude={lng}. "
                             f"Latitude must be between -90 and 90, and longitude between -180 and 180.")

        # Privacy Snap: snap to nearest academic campus if within 45km
        nearest_inst = find_nearest_institution(lat_f, lng_f, max_distance_km=45.0)
        if nearest_inst:
            final_lat = nearest_inst["lat"]
            final_lng = nearest_inst["lng"]
            if not institution:
                institution = nearest_inst["name"]
            if not city:
                city = nearest_inst["city"]
            if not state:
                state = nearest_inst["state"]
        else:
            # Snap to nearest city centroid
            near_city, city_info, _ = find_nearest_city(lat_f, lng_f)
            final_lat = city_info["lat"]
            final_lng = city_info["lng"]
            if not city:
                city = near_city
            if not state:
                state = city_info["state"]

    # Step 2: If coordinates were not passed directly, resolve from institution or city text
    if final_lat is None or final_lng is None:
        res_lat, res_lng, matched_inst, matched_city, matched_state = resolve_location_to_coords(institution, city)
        if res_lat is not None and res_lng is not None:
            final_lat = res_lat
            final_lng = res_lng
            if matched_inst and not institution:
                institution = matched_inst
            if matched_city and not city:
                city = matched_city
            if matched_state and not state:
                state = matched_state

    # Step 3: If location_share_mode is 'city' and city exists, center on city
    if location_share_mode == "city" and city in VERIFIED_CITIES:
        final_lat = VERIFIED_CITIES[city]["lat"]
        final_lng = VERIFIED_CITIES[city]["lng"]

    # Step 4: Validate final coordinates before persisting
    if final_lat is not None and final_lng is not None:
        valid, final_lat, final_lng = validate_coordinates(final_lat, final_lng)
        if not valid:
            raise ValueError("Resolved coordinates are invalid.")

    now_str = datetime.now().isoformat(timespec="seconds")

    cur = db_conn.cursor()
    cur.execute("""
        UPDATE users
        SET institution = ?,
            city = ?,
            state = ?,
            latitude = ?,
            longitude = ?,
            location_share_mode = ?,
            location_updated_at = ?
        WHERE id = ?
    """, (institution, city, state, final_lat, final_lng, location_share_mode, now_str, user_id))
    db_conn.commit()

    return {
        "success": True,
        "institution": institution,
        "city": city,
        "state": state,
        "latitude": final_lat,
        "longitude": final_lng,
        "location_share_mode": location_share_mode
    }


def get_peer_map_markers(db_conn, current_user_id, filter_skill=None, filter_level=None,
                         filter_city=None, filter_availability=None):
    """
    Retrieves peer students with verified competencies formatted for Leaflet.js rendering.
    
    Guarantees:
    - Never generates fake, pseudo-random, or hash-offset coordinates.
    - Excludes users who have opted out (location_share_mode = 'none').
    - Excludes users without valid geographical coordinates.
    - Supports accurate multi-criteria filtering by skill, proficiency level, city, and availability.
    - Accurately renders student credentials and reciprocal Skill Swap matching.
    """
    cur = db_conn.cursor()

    # 1. Fetch current user's learning skills to compute match percentage
    cur.execute("SELECT skill FROM learning_skills WHERE user_id = ?", (current_user_id,))
    my_learning = {r["skill"].lower() for r in cur.fetchall()}

    # 2. Fetch all student peers with location data
    cur.execute("""
        SELECT id, name, course, year, institution, city, state, latitude, longitude, location_share_mode
        FROM users
        WHERE id != ? AND role = 'student'
        ORDER BY id
    """, (current_user_id,))
    peers = cur.fetchall()

    markers = []

    for p in peers:
        peer_id = p["id"]
        share_mode = p["location_share_mode"] if "location_share_mode" in p.keys() and p["location_share_mode"] else "institution"

        # Privacy check: If peer has chosen 'none', do not plot on public map
        if share_mode == "none":
            continue

        raw_lat = p["latitude"] if "latitude" in p.keys() else None
        raw_lng = p["longitude"] if "longitude" in p.keys() else None
        institution = p["institution"] if "institution" in p.keys() and p["institution"] else ""
        city = p["city"] if "city" in p.keys() and p["city"] else ""
        state = p["state"] if "state" in p.keys() and p["state"] else ""

        # Validate coordinates
        valid_coords, lat, lng = validate_coordinates(raw_lat, raw_lng)

        # Fallback: If lat/lng not in columns yet, try resolving from institution or city
        if not valid_coords:
            res_lat, res_lng, r_inst, r_city, r_state = resolve_location_to_coords(institution, city)
            if res_lat is not None and res_lng is not None:
                valid_coords, lat, lng = validate_coordinates(res_lat, res_lng)
                if not institution and r_inst:
                    institution = r_inst
                if not city and r_city:
                    city = r_city
                if not state and r_state:
                    state = r_state

        # If STILL no valid coordinates, check if user has a deterministic campus assignment (backward compat)
        if not valid_coords and institution:
            # Try finding institution in verified list
            for inst in VERIFIED_INSTITUTIONS:
                if inst["name"].lower() in institution.lower() or institution.lower() in inst["name"].lower():
                    valid_coords, lat, lng = validate_coordinates(inst["lat"], inst["lng"])
                    city = inst["city"]
                    state = inst["state"]
                    break

        # If user genuinely has NO valid location data, DO NOT place them at a fake location!
        if not valid_coords:
            continue

        # Fetch verified skills
        cur.execute("SELECT skill, level, score FROM skill_assessments WHERE user_id = ? ORDER BY skill", (peer_id,))
        verified_skills = [dict(r) for r in cur.fetchall()]

        # Fetch learning skills
        cur.execute("SELECT skill FROM learning_skills WHERE user_id = ? ORDER BY skill", (peer_id,))
        learning_skills = [r["skill"] for r in cur.fetchall()]

        # Filter check: Skill filter
        if filter_skill and filter_skill != "all":
            has_skill = any(v["skill"].lower() == filter_skill.lower() for v in verified_skills)
            if not has_skill:
                continue

        # Filter check: Proficiency level filter
        if filter_level and filter_level != "all":
            has_level = any(v["level"].lower() == filter_level.lower() for v in verified_skills)
            if not has_level:
                continue

        # Filter check: City filter
        if filter_city and filter_city != "all":
            if not city or filter_city.lower() not in city.lower():
                continue

        # Filter check: Availability filter ('available' means peer has verified skills to teach)
        is_available = len(verified_skills) > 0
        if filter_availability and filter_availability == "available":
            if not is_available:
                continue

        # Calculate reciprocal match percentage
        peer_teach_set = {v["skill"].lower() for v in verified_skills}
        if my_learning:
            overlap = len(my_learning & peer_teach_set)
            match_pct = min(98, max(25, round((overlap / len(my_learning)) * 100) + 20 if overlap else 25))
        else:
            match_pct = 50 if verified_skills else 20

        # Construct informative location label
        location_label = institution if institution else (f"{city}, {state}" if state else city)
        if not location_label:
            location_label = f"Campus Lat {lat}, Lng {lng}"

        markers.append({
            "id": peer_id,
            "name": p["name"],
            "course": p["course"],
            "year": p["year"],
            "institution": institution,
            "city": city,
            "state": state,
            "location_label": location_label,
            "zone": location_label,  # for backward-compat with any legacy templates
            "lat": lat,
            "lng": lng,
            "coordinates": [lat, lng],
            "match": match_pct,
            "verified_skills": verified_skills,
            "learning_skills": learning_skills,
            "is_available": is_available,
            "location_share_mode": share_mode,
            "is_demo_coords": False,
            "location_disclaimer": "Verified academic campus coordinates. Residential privacy protected."
        })

    return markers


def get_available_cities_list(db_conn):
    """
    Returns a distinct list of cities where peers or institutions are present.
    """
    cur = db_conn.cursor()
    cur.execute("SELECT DISTINCT city FROM users WHERE role = 'student' AND city IS NOT NULL AND city != '' ORDER BY city")
    db_cities = [r[0] for r in cur.fetchall() if r[0]]

    # Union with verified cities catalog
    all_cities = sorted(list(set(db_cities) | set(VERIFIED_CITIES.keys())))
    return all_cities
