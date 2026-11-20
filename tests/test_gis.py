import unittest
import json
import os
import tempfile
from app import create_app
from app.db import init_db, get_direct_db
from app.services.gis_service import (
    validate_coordinates,
    calculate_haversine_distance,
    find_nearest_institution,
    find_nearest_city,
    resolve_location_to_coords,
    generate_safe_approximate_coords,
    update_student_location,
    get_peer_map_markers,
    get_available_cities_list,
    VERIFIED_INSTITUTIONS,
    VERIFIED_CITIES
)


class GISSKillMapTestCase(unittest.TestCase):
    def setUp(self):
        self.temp_db_fd, self.temp_db_path = tempfile.mkstemp(suffix=".db")
        self.app = create_app({
            "TESTING": True,
            "DATABASE": self.temp_db_path,
            "SECRET_KEY": "test-gis-secret-key"
        })
        self.client = self.app.test_client()

        with self.app.app_context():
            init_db(self.temp_db_path)

    def tearDown(self):
        os.close(self.temp_db_fd)
        if os.path.exists(self.temp_db_path):
            try:
                os.remove(self.temp_db_path)
            except PermissionError:
                pass

    def register_and_login_user(self, name, email, password):
        self.client.post("/signup", data={
            "name": name,
            "email": email,
            "course": "Computer Science",
            "year": "3rd Year",
            "password": password,
            "confirm_password": password
        }, follow_redirects=True)
        from app.services.email_service import get_test_outbox
        outbox = get_test_outbox()
        if outbox:
            self.client.post("/verify-otp", data={"email": email, "otp": outbox[-1]["otp"]}, follow_redirects=True)
        self.client.post("/login", data={"email": email, "password": password}, follow_redirects=True)

    # 1. Test Geographical Coordinate Validation & Bounds
    def test_coordinate_validation(self):
        # Valid Bengaluru coordinates
        valid, lat, lng = validate_coordinates(12.9716, 77.5946)
        self.assertTrue(valid)
        self.assertEqual(lat, 12.9716)
        self.assertEqual(lng, 77.5946)

        # Valid string numbers
        valid, lat, lng = validate_coordinates("13.0219", "77.5671")
        self.assertTrue(valid)
        self.assertEqual(lat, 13.0219)
        self.assertEqual(lng, 77.5671)

        # Invalid: Latitude > 90
        valid, lat, lng = validate_coordinates(95.0, 77.5946)
        self.assertFalse(valid)
        self.assertIsNone(lat)

        # Invalid: Latitude < -90
        valid, lat, lng = validate_coordinates(-95.0, 77.5946)
        self.assertFalse(valid)

        # Invalid: Longitude > 180
        valid, lat, lng = validate_coordinates(12.9716, 185.0)
        self.assertFalse(valid)

        # Invalid: Longitude < -180
        valid, lat, lng = validate_coordinates(12.9716, -185.0)
        self.assertFalse(valid)

        # Invalid: Non-numeric strings
        valid, lat, lng = validate_coordinates("invalid_lat", "invalid_lng")
        self.assertFalse(valid)

        # Invalid: None values
        valid, lat, lng = validate_coordinates(None, 77.5946)
        self.assertFalse(valid)
        valid, lat, lng = validate_coordinates(12.9716, None)
        self.assertFalse(valid)

    # 2. Test Reversed Coordinate Detection
    def test_reversed_coordinates_detection(self):
        # Someone passed (77.5946, 12.9716) where 77.5946 was given as latitude and 12.9716 as longitude
        # While 77.5946 is technically < 90, in India, latitude is 8-37 and longitude is 68-97.
        # But if latitude > 90 (e.g. 100.5, 12.9), it's strictly rejected:
        valid, _, _ = validate_coordinates(105.0, 12.9)
        self.assertFalse(valid)

    # 3. Test Haversine Distance Calculation
    def test_haversine_distance(self):
        # IISc Bangalore (13.0219, 77.5671) to RVCE Bangalore (12.9237, 77.4987)
        # Distance across Bangalore is approx 13-15 km
        dist = calculate_haversine_distance(13.0219, 77.5671, 12.9237, 77.4987)
        self.assertGreater(dist, 10.0)
        self.assertLess(dist, 20.0)

        # Distance between identical points is 0
        dist_zero = calculate_haversine_distance(12.9716, 77.5946, 12.9716, 77.5946)
        self.assertEqual(dist_zero, 0.0)

        # Distance between Bengaluru and Hyderabad is approx 500 km
        dist_blr_hyd = calculate_haversine_distance(12.9716, 77.5946, 17.3850, 78.4867)
        self.assertGreater(dist_blr_hyd, 450.0)
        self.assertLess(dist_blr_hyd, 550.0)

    # 4. Test Verified Institutions Catalog Accuracy (Bengaluru & Other Indian Cities)
    def test_verified_institutions_catalog_accuracy(self):
        self.assertGreaterEqual(len(VERIFIED_INSTITUTIONS), 20)

        # Verify Bengaluru institutions
        bmsce = next((inst for inst in VERIFIED_INSTITUTIONS if "BMS" in inst["name"]), None)
        self.assertIsNotNone(bmsce)
        self.assertEqual(bmsce["city"], "Bengaluru")
        self.assertAlmostEqual(bmsce["lat"], 12.9410, delta=0.01)
        self.assertAlmostEqual(bmsce["lng"], 77.5655, delta=0.01)

        # Verify Hyderabad institutions
        iiith = next((inst for inst in VERIFIED_INSTITUTIONS if "IIIT Hyderabad" in inst["name"]), None)
        self.assertIsNotNone(iiith)
        self.assertEqual(iiith["city"], "Hyderabad")
        self.assertAlmostEqual(iiith["lat"], 17.4455, delta=0.01)
        self.assertAlmostEqual(iiith["lng"], 78.3489, delta=0.01)

        # Verify Chennai institutions
        iitm = next((inst for inst in VERIFIED_INSTITUTIONS if "IIT Madras" in inst["name"]), None)
        self.assertIsNotNone(iitm)
        self.assertEqual(iitm["city"], "Chennai")
        self.assertAlmostEqual(iitm["lat"], 12.9915, delta=0.01)

        # Verify Mumbai institutions
        iitb = next((inst for inst in VERIFIED_INSTITUTIONS if "IIT Bombay" in inst["name"]), None)
        self.assertIsNotNone(iitb)
        self.assertEqual(iitb["city"], "Mumbai")
        self.assertAlmostEqual(iitb["lat"], 19.1334, delta=0.01)

        # Verify Pune institutions
        coep = next((inst for inst in VERIFIED_INSTITUTIONS if "COEP" in inst["name"]), None)
        self.assertIsNotNone(coep)
        self.assertEqual(coep["city"], "Pune")
        self.assertAlmostEqual(coep["lat"], 18.5293, delta=0.01)

        # Verify Delhi institutions
        dtu = next((inst for inst in VERIFIED_INSTITUTIONS if "DTU" in inst["name"]), None)
        self.assertIsNotNone(dtu)
        self.assertEqual(dtu["city"], "Delhi NCR")
        self.assertAlmostEqual(dtu["lat"], 28.7501, delta=0.01)

    # 5. Test Geocoding Snapping to Nearest Campus (Privacy Protection)
    def test_nearest_institution_privacy_snap(self):
        # A student residential GPS coordinate near Malleshwaram (13.0200, 77.5650)
        # Should snap to IISc Bangalore
        nearest = find_nearest_institution(13.0200, 77.5650, max_distance_km=10.0)
        self.assertIsNotNone(nearest)
        self.assertIn("Indian Institute of Science", nearest["name"])
        self.assertLess(nearest["distance_km"], 2.0)

        # Far away coordinate (e.g. middle of Arabian Sea)
        far_away = find_nearest_institution(15.0, 70.0, max_distance_km=45.0)
        self.assertIsNone(far_away)

    # 6. Test Textual Resolution of Location to Coordinates
    def test_resolve_location_to_coords(self):
        # Alias match
        lat, lng, inst, city, state = resolve_location_to_coords("RVCE", "Bengaluru")
        self.assertIsNotNone(lat)
        self.assertIsNotNone(lng)
        self.assertIn("RV College", inst)
        self.assertEqual(city, "Bengaluru")

        # City match
        lat, lng, inst, city, state = resolve_location_to_coords("", "Hyderabad")
        self.assertIsNotNone(lat)
        self.assertAlmostEqual(lat, 17.3850, delta=0.05)
        self.assertEqual(city, "Hyderabad")

    # 7. Test Backward Compatibility of Deterministic Campus Coordinates
    def test_backward_compatibility_coords(self):
        lat1, lng1, name1 = generate_safe_approximate_coords(1)
        lat2, lng2, name2 = generate_safe_approximate_coords(2)

        self.assertAlmostEqual(lat1, 12.97, delta=0.5)
        self.assertAlmostEqual(lng1, 77.59, delta=0.5)
        self.assertTrue(name1)

        # Deterministic repeat check
        lat1_rep, lng1_rep, name1_rep = generate_safe_approximate_coords(1)
        self.assertEqual(lat1, lat1_rep)
        self.assertEqual(lng1, lng1_rep)
        self.assertEqual(name1, name1_rep)

    # 8. Test Student Location Update & Privacy Enforcement
    def test_update_student_location_and_privacy(self):
        with self.app.app_context():
            conn = get_direct_db(self.temp_db_path)
            cur = conn.cursor()

            # Create a test student
            cur.execute("""
                INSERT INTO users (name, email, password_hash, role, course, year, created_at)
                VALUES ('Student Pune', 'pune@test.edu', 'hash123', 'student', 'B.Tech', '3rd Year', '2026-10-01')
            """)
            conn.commit()
            student_id = cur.lastrowid

            # Update location to COEP Pune
            res = update_student_location(
                conn,
                student_id,
                institution="COEP Technological University",
                city="Pune",
                state="Maharashtra",
                location_share_mode="institution"
            )
            self.assertTrue(res["success"])
            self.assertAlmostEqual(res["latitude"], 18.5293, delta=0.01)
            self.assertAlmostEqual(res["longitude"], 73.8565, delta=0.01)

            # Test invalid coordinates rejection
            with self.assertRaises(ValueError):
                update_student_location(conn, student_id, lat=120.0, lng=77.0)

            # Test setting privacy to 'none'
            res_priv = update_student_location(conn, student_id, location_share_mode="none")
            self.assertEqual(res_priv["location_share_mode"], "none")

            # Check that student is hidden when share_mode == 'none'
            markers = get_peer_map_markers(conn, current_user_id=999)
            student_marker = next((m for m in markers if m["id"] == student_id), None)
            self.assertIsNone(student_marker, "Student with location_share_mode='none' must be hidden from map")

            # Re-enable sharing as 'institution'
            update_student_location(conn, student_id, location_share_mode="institution")
            markers_visible = get_peer_map_markers(conn, current_user_id=999)
            student_marker_vis = next((m for m in markers_visible if m["id"] == student_id), None)
            self.assertIsNotNone(student_marker_vis, "Student with location_share_mode='institution' must be visible")
            self.assertEqual(student_marker_vis["city"], "Pune")

    # 9. Test Missing Coordinates Handling (No Fake Coordinates)
    def test_missing_coordinates_not_silently_faked(self):
        with self.app.app_context():
            conn = get_direct_db(self.temp_db_path)
            cur = conn.cursor()

            # Create student with NO location, NO city, NO institution
            cur.execute("""
                INSERT INTO users (name, email, password_hash, role, course, year, created_at, latitude, longitude, institution, city)
                VALUES ('Ghost Student', 'ghost@test.edu', 'hash123', 'student', 'B.Tech', '2nd Year', '2026-10-01', NULL, NULL, '', '')
            """)
            conn.commit()
            ghost_id = cur.lastrowid

            markers = get_peer_map_markers(conn, current_user_id=999)
            ghost_marker = next((m for m in markers if m["id"] == ghost_id), None)
            self.assertIsNone(ghost_marker, "Student without any location must NOT be plotted with fake default coordinates")

    # 10. Test Duplicate Locations (Multiple students at same institution)
    def test_duplicate_locations_handled_cleanly(self):
        with self.app.app_context():
            conn = get_direct_db(self.temp_db_path)
            cur = conn.cursor()

            # Create two students at the exact same institution (RVCE Bengaluru)
            cur.execute("""
                INSERT INTO users (name, email, password_hash, role, course, year, created_at, institution, city, state, latitude, longitude, location_share_mode)
                VALUES ('Peer 1 RVCE', 'rvce1@test.edu', 'h', 'student', 'CSE', '3rd', '2026-10-01', 'RV College of Engineering (RVCE)', 'Bengaluru', 'Karnataka', 12.9237, 77.4987, 'institution')
            """)
            cur.execute("""
                INSERT INTO users (name, email, password_hash, role, course, year, created_at, institution, city, state, latitude, longitude, location_share_mode)
                VALUES ('Peer 2 RVCE', 'rvce2@test.edu', 'h', 'student', 'ECE', '4th', '2026-10-01', 'RV College of Engineering (RVCE)', 'Bengaluru', 'Karnataka', 12.9237, 77.4987, 'institution')
            """)
            conn.commit()

            markers = get_peer_map_markers(conn, current_user_id=999)
            rvce_markers = [m for m in markers if m["institution"] == "RV College of Engineering (RVCE)"]
            self.assertGreaterEqual(len(rvce_markers), 2)
            # Both have authentic coordinates
            for m in rvce_markers:
                self.assertEqual(m["lat"], 12.9237)
                self.assertEqual(m["lng"], 77.4987)

    # 11. Test API /api/update-location & Unauthorized / Invalid Checks
    def test_api_update_location(self):
        # Unauthorized check
        unauth_res = self.client.post("/api/update-location", json={"city": "Pune"})
        self.assertEqual(unauth_res.status_code, 401)

        # Register & Login
        self.register_and_login_user("API Student", "api_loc@test.edu", "password123")

        # Valid update with institution
        res = self.client.post("/api/update-location", json={
            "institution": "IIIT Hyderabad (IIIT-H)",
            "city": "Hyderabad",
            "state": "Telangana",
            "location_share_mode": "institution"
        })
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["success"])
        self.assertEqual(data["location"]["city"], "Hyderabad")
        self.assertAlmostEqual(data["location"]["latitude"], 17.4455, delta=0.01)

        # Invalid coordinates rejected
        res_inv = self.client.post("/api/update-location", json={
            "latitude": 999.0,
            "longitude": 77.0
        })
        self.assertEqual(res_inv.status_code, 400)
        self.assertIn("error", res_inv.get_json())

    # 12. Test API /api/gis-markers Filtering
    def test_api_gis_markers_filtering(self):
        self.register_and_login_user("Filter Tester", "filter_tester@test.edu", "pass123")

        # Query markers for all
        res = self.client.get("/api/gis-markers")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["success"])
        self.assertIn("markers", data)
        self.assertIn("center", data)
        self.assertIn("cities", data)

        # Filter by city
        res_city = self.client.get("/api/gis-markers?city=Hyderabad")
        self.assertEqual(res_city.status_code, 200)
        data_city = res_city.get_json()
        for m in data_city["markers"]:
            self.assertEqual(m["city"], "Hyderabad")


if __name__ == "__main__":
    unittest.main()
