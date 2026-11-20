import unittest
from app.db import (
    translate_query_for_postgres,
    PostgresRow,
    normalize_postgres_url,
    get_db
)
from app import create_app


class TestDBAdapter(unittest.TestCase):
    def test_query_translation(self):
        q1 = "SELECT * FROM users WHERE id = ? AND email = ?"
        self.assertEqual(translate_query_for_postgres(q1), "SELECT * FROM users WHERE id = %s AND email = %s")

        q2 = "SELECT * FROM feedback WHERE note = 'Is this working?' AND status = ?"
        self.assertEqual(translate_query_for_postgres(q2), "SELECT * FROM feedback WHERE note = 'Is this working?' AND status = %s")

    def test_row_compatibility(self):
        cols = ["id", "name", "email", "points"]
        vals = [101, "Test User", "test@domain.com", 50]
        row = PostgresRow(cols, vals)

        self.assertEqual(row[0], 101)
        self.assertEqual(row[1], "Test User")
        self.assertEqual(row["id"], 101)
        self.assertEqual(row["name"], "Test User")
        self.assertEqual(row["email"], "test@domain.com")
        self.assertEqual(row.get("points"), 50)
        self.assertEqual(row.get("nonexistent", "default"), "default")
        self.assertEqual(dict(row), {"id": 101, "name": "Test User", "email": "test@domain.com", "points": 50})
        self.assertEqual(list(row.keys()), cols)

    def test_normalize_postgres_url(self):
        # Converts postgres:// to postgresql:// and adds sslmode=require
        url1 = "postgres://user:pass@ep-test.supabase.co:5432/postgres"
        norm1 = normalize_postgres_url(url1)
        self.assertTrue(norm1.startswith("postgresql://"))
        self.assertIn("sslmode=require", norm1)

        # Preserves existing parameters and appends sslmode=require
        url2 = "postgresql://user:pass@ep-test.supabase.co:5432/postgres?channel=1"
        norm2 = normalize_postgres_url(url2)
        self.assertTrue(norm2.startswith("postgresql://"))
        self.assertIn("&sslmode=require", norm2)

        # Does not duplicate if already present
        url3 = "postgresql://user:pass@ep-test.supabase.co:5432/postgres?sslmode=require"
        norm3 = normalize_postgres_url(url3)
        self.assertEqual(norm3.count("sslmode=require"), 1)

    def test_production_missing_database_url_fails_explicitly(self):
        # In production mode without DATABASE_URL, get_db must raise RuntimeError
        app = create_app({
            "TESTING": True,
            "IS_PRODUCTION": True,
            "DATABASE_URL": None
        })
        with app.app_context():
            with self.assertRaises(RuntimeError) as ctx:
                get_db()
            self.assertIn("DATABASE_URL", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()

