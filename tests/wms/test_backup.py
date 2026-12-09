"""Backup and export: full ZIP and Excel for admins, single tables for managers, no secrets."""

import csv
import io
import json
import zipfile

from openpyxl import load_workbook


def test_full_zip_backup_has_every_table_but_no_secrets(admin, db_session):
    res = admin.get("/api/backup/download?format=zip")
    assert res.status_code == 200 and res.headers["content-type"] == "application/zip"
    assert "attachment" in res.headers["content-disposition"]
    z = zipfile.ZipFile(io.BytesIO(res.content))
    names = set(z.namelist())
    assert {"products.csv", "orders.csv", "stock.csv", "stock_movements.csv", "users.csv", "manifest.json"} <= names
    assert "auth_tokens.csv" not in names
    users = list(csv.reader(io.StringIO(z.read("users.csv").decode())))
    assert "password_hash" not in users[0] and "email" in users[0] and len(users) > 1
    m = json.loads(z.read("manifest.json"))
    products = list(csv.reader(io.StringIO(z.read("products.csv").decode())))
    assert m["tables"]["products"] == len(products) - 1 > 0
    assert "$2" not in z.read("users.csv").decode()  # no bcrypt hashes anywhere

    s = admin.get("/api/backup").json()
    assert s["last_backup"]["format"] == "zip" and s["last_backup"]["days_ago"] == 0 and s["can_backup"]


def test_excel_backup_has_a_sheet_per_table(admin):
    res = admin.get("/api/backup/download?format=xlsx")
    assert res.status_code == 200
    wb = load_workbook(io.BytesIO(res.content), read_only=True)
    assert wb.sheetnames[0] == "About" and "Products" in wb.sheetnames and "Orders" in wb.sheetnames
    header = next(wb["People (no passwords)"].iter_rows(values_only=True))
    assert "password_hash" not in header


def test_managers_export_tables_but_not_people_or_full_backups(manager, operator):
    res = manager.get("/api/export/orders")
    assert res.status_code == 200 and res.headers["content-type"].startswith("text/csv")
    assert res.text.splitlines()[0].startswith("id,")
    assert manager.get("/api/export/users").status_code == 403
    assert manager.get("/api/export/auth_tokens").status_code == 404
    assert manager.get("/api/export/nope").status_code == 404
    assert manager.get("/api/backup/download").status_code == 403
    s = manager.get("/api/backup").json()
    assert not s["can_backup"] and next(d for d in s["datasets"] if d["name"] == "users")["allowed"] is False
    assert operator.get("/api/backup").status_code == 403
    assert operator.get("/api/export/orders").status_code == 403
