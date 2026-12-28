"""Create the database (and demo data on first run only)."""
import database

conn = database.init()
print("Database ready:", database.DATA_DIR / database.MAIN_DB)
conn.close()
