from flask import Blueprint, render_template, request, redirect, url_for, session, jsonify
from app.db import get_db
from app.services.gis_service import (
    get_peer_map_markers,
    get_available_cities_list,
    update_student_location,
    VERIFIED_INSTITUTIONS,
    VERIFIED_CITIES,
    validate_coordinates,
    find_nearest_institution,
    find_nearest_city
)
from app.config import ALL_SKILLS

gis_bp = Blueprint("gis", __name__)


@gis_bp.route("/gis-map")
def gis_map_view():
    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("auth.login"))

    db = get_db()
    user = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()

    # Preload initial peer markers
    markers = get_peer_map_markers(db, user_id)
    cities = get_available_cities_list(db)

    return render_template(
        "gis_map.html",
        page="gis-map",
        user=user,
        markers=markers,
        all_skills=ALL_SKILLS,
        levels=["Beginner", "Intermediate", "Advanced", "Expert"],
        available_cities=cities,
        institutions_catalog=VERIFIED_INSTITUTIONS
    )


@gis_bp.route("/api/gis-markers")
def api_gis_markers():
    """
    Returns verified peer markers with accurate coordinates, support for multi-criteria
    filtering (skill, level, city, availability), and dynamic map centering.
    """
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    skill_filter = request.args.get("skill", "all")
    level_filter = request.args.get("level", "all")
    city_filter = request.args.get("city", "all")
    avail_filter = request.args.get("availability", "all")

    db = get_db()
    markers = get_peer_map_markers(
        db,
        user_id,
        filter_skill=skill_filter,
        filter_level=level_filter,
        filter_city=city_filter,
        filter_availability=avail_filter
    )

    # Current user location info
    user = db.execute("SELECT id, name, institution, city, state, latitude, longitude, location_share_mode FROM users WHERE id = ?", (user_id,)).fetchone()

    user_loc = {
        "has_location": bool(user and user["latitude"] and user["longitude"]),
        "institution": user["institution"] if user and "institution" in user.keys() else "",
        "city": user["city"] if user and "city" in user.keys() else "",
        "state": user["state"] if user and "state" in user.keys() else "",
        "lat": user["latitude"] if user and "latitude" in user.keys() else None,
        "lng": user["longitude"] if user and "longitude" in user.keys() else None,
        "share_mode": user["location_share_mode"] if user and "location_share_mode" in user.keys() else "institution"
    }

    # Dynamic center calculation:
    # 1. User's own location if available
    # 2. Centroid of returned markers
    # 3. Selected city centroid
    # 4. Bengaluru default
    if city_filter != "all" and city_filter in VERIFIED_CITIES:
        center = [VERIFIED_CITIES[city_filter]["lat"], VERIFIED_CITIES[city_filter]["lng"]]
    elif user_loc["has_location"] and user_loc["lat"] and user_loc["lng"]:
        center = [user_loc["lat"], user_loc["lng"]]
    elif markers:
        avg_lat = sum(m["lat"] for m in markers) / len(markers)
        avg_lng = sum(m["lng"] for m in markers) / len(markers)
        center = [round(avg_lat, 6), round(avg_lng, 6)]
    else:
        center = [12.9716, 77.5946]

    cities = get_available_cities_list(db)

    return jsonify({
        "success": True,
        "count": len(markers),
        "markers": markers,
        "center": center,
        "cities": cities,
        "user_location": user_loc,
        "privacy_notice": "Student locations represent verified academic institutions and campuses. Precise residential GPS coordinates are never published publicly."
    })


@gis_bp.route("/api/gis-institutions")
def api_gis_institutions():
    """
    Returns list of verified institutions from the catalog for autocompletion or selection.
    """
    return jsonify({
        "success": True,
        "institutions": VERIFIED_INSTITUTIONS,
        "cities": list(VERIFIED_CITIES.keys())
    })


@gis_bp.route("/api/update-location", methods=["POST"])
def api_update_location():
    """
    Allows a student to voluntarily set or update their campus or city location.
    
    Accepts:
    - institution (string, optional)
    - city (string, optional)
    - state (string, optional)
    - latitude / longitude (float, optional browser GPS coordinates)
    - location_share_mode ('institution' | 'city' | 'none')
    
    Security:
    - Enforces authentication and student identity.
    - Validates latitude (-90 to 90) and longitude (-180 to 180).
    - Snaps raw browser GPS coordinates to the nearest campus or city to protect residential privacy.
    - Rejects invalid coordinates with 400 Bad Request.
    """
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    data = request.get_json(silent=True) or request.form

    institution = data.get("institution", "")
    city = data.get("city", "")
    state = data.get("state", "")
    lat = data.get("latitude")
    lng = data.get("longitude")
    share_mode = data.get("location_share_mode", "institution")

    # If lat/lng passed as strings, parse them
    if lat is not None and lat != "":
        try:
            lat = float(lat)
        except (ValueError, TypeError):
            return jsonify({"error": "Invalid latitude value. Latitude must be a valid float between -90 and 90."}), 400

    if lng is not None and lng != "":
        try:
            lng = float(lng)
        except (ValueError, TypeError):
            return jsonify({"error": "Invalid longitude value. Longitude must be a valid float between -180 and 180."}), 400

    db = get_db()
    try:
        result = update_student_location(
            db_conn=db,
            user_id=user_id,
            institution=institution,
            city=city,
            state=state,
            lat=lat,
            lng=lng,
            location_share_mode=share_mode
        )
        return jsonify({
            "success": True,
            "message": "Your academic location and map visibility have been successfully updated!",
            "location": result
        })
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        db.rollback()
        return jsonify({"error": "Failed to update location. Please try again."}), 500
