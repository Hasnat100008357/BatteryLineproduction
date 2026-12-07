from __future__ import annotations

import os
import sqlite3
import secrets
from datetime import date, datetime, timedelta
from typing import Dict, List

from flask import Flask, flash, jsonify, redirect, render_template, request, url_for

from cmms_database import connect, initialize, log_change


app = Flask(__name__)
app.secret_key = os.environ.get("CMMS_SECRET_KEY") or secrets.token_hex(32)
initialize()


def maintenance_status() -> List[dict]:
    today = date.today()
    with connect() as connection:
        assets = connection.execute(
            "SELECT assets.*, (SELECT GROUP_CONCAT(part_number, ', ') FROM parts WHERE parts.asset_tag = assets.asset_tag) AS part_numbers "
            "FROM assets ORDER BY asset_tag"
        ).fetchall()
    results = []
    for row in assets:
        asset = dict(row)
        last_service = date.fromisoformat(asset["last_service"])
        due_date = last_service + timedelta(days=asset["interval_days"])
        overdue_days = max(0, (today - due_date).days)
        days_until = max(0, (due_date - today).days)
        asset.update({
            "due_date": due_date.isoformat(),
            "days_overdue": overdue_days,
            "days_until_due": days_until,
            "status": "Overdue" if overdue_days else ("Due today" if due_date == today else "Upcoming"),
        })
        results.append(asset)
    return results


def load_parts() -> List[dict]:
    with connect() as connection:
        rows = connection.execute(
            "SELECT parts.*, assets.name AS asset_name FROM parts JOIN assets USING (asset_tag) ORDER BY parts.part_number"
        ).fetchall()
    return [dict(row) for row in rows]


def load_history() -> List[dict]:
    with connect() as connection:
        rows = connection.execute("SELECT * FROM change_history ORDER BY id DESC LIMIT 30").fetchall()
    return [dict(row) for row in rows]


@app.get("/")
def dashboard():
    with connect() as connection:
        records = connection.execute(
            "SELECT maintenance.*, assets.name AS asset_name FROM maintenance JOIN assets USING (asset_tag) ORDER BY performed_on DESC, maintenance.id DESC LIMIT 8"
        ).fetchall()
    return render_template("dashboard.html", assets=maintenance_status(), parts=load_parts(), history=load_history(), records=[dict(row) for row in records])


@app.route("/parts", methods=["GET", "POST"])
def parts_page():
    if request.method == "POST":
        part_number = request.form.get("part_number", "").strip()
        name = request.form.get("name", "").strip()
        asset_tag = request.form.get("asset_tag", "").strip()
        try:
            on_hand = max(0, int(request.form.get("on_hand", "0")))
            reorder_level = max(0, int(request.form.get("reorder_level", "1")))
            if not all((part_number, name, asset_tag)):
                raise ValueError("All part fields are required.")
            with connect() as connection:
                connection.execute(
                    "INSERT INTO parts (part_number, name, asset_tag, on_hand, reorder_level) VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT(part_number) DO UPDATE SET name=excluded.name, asset_tag=excluded.asset_tag, on_hand=excluded.on_hand, reorder_level=excluded.reorder_level",
                    (part_number, name, asset_tag, on_hand, reorder_level),
                )
                log_change(connection, part_number, "Part saved", "{} on hand; reorder at {}".format(on_hand, reorder_level))
            flash("Part inventory saved.", "success")
        except (ValueError, sqlite3.IntegrityError) as error:
            flash(str(error) or "Check the part and asset details.", "error")
        return redirect(url_for("parts_page"))
    with connect() as connection:
        assets = connection.execute("SELECT asset_tag, name FROM assets ORDER BY asset_tag").fetchall()
    return render_template("parts.html", parts=load_parts(), assets=[dict(row) for row in assets])


@app.route("/maintenance", methods=["GET", "POST"])
def maintenance_page():
    if request.method == "POST":
        asset_tag = request.form.get("asset_tag", "").strip()
        technician = request.form.get("technician", "").strip()
        work_order = request.form.get("work_order", "").strip()
        performed_on = request.form.get("performed_on", "").strip() or date.today().isoformat()
        notes = request.form.get("notes", "").strip()
        try:
            date.fromisoformat(performed_on)
            if not all((asset_tag, technician, work_order, notes)):
                raise ValueError("Asset, technician, work order, and work notes are required.")
            with connect() as connection:
                asset = connection.execute("SELECT name FROM assets WHERE asset_tag = ?", (asset_tag,)).fetchone()
                if asset is None:
                    raise ValueError("Select a valid maintenance asset.")
                connection.execute(
                    "INSERT INTO maintenance (asset_tag, performed_on, technician, work_order, notes) VALUES (?, ?, ?, ?, ?)",
                    (asset_tag, performed_on, technician, work_order, notes),
                )
                connection.execute("UPDATE assets SET last_service = ? WHERE asset_tag = ?", (performed_on, asset_tag))
                log_change(connection, asset_tag, "Maintenance recorded", "{} / {} / {}".format(performed_on, work_order, notes))
            flash("Maintenance recorded for {}.".format(asset["name"]), "success")
        except ValueError as error:
            flash(str(error), "error")
        return redirect(url_for("maintenance_page"))
    with connect() as connection:
        assets = connection.execute("SELECT asset_tag, name FROM assets ORDER BY asset_tag").fetchall()
        records = connection.execute(
            "SELECT maintenance.*, assets.name AS asset_name FROM maintenance JOIN assets USING (asset_tag) ORDER BY performed_on DESC, maintenance.id DESC"
        ).fetchall()
    return render_template("maintenance.html", assets=[dict(row) for row in assets], records=[dict(row) for row in records], today=date.today().isoformat())


@app.get("/instructions")
def instructions_page():
    with connect() as connection:
        assets = connection.execute("SELECT * FROM assets ORDER BY asset_tag").fetchall()
    return render_template("instructions.html", assets=[dict(row) for row in assets])


@app.get("/api/parts")
def parts_api():
    return jsonify(load_parts())


@app.get("/api/maintenance-status")
def maintenance_status_api():
    return jsonify(maintenance_status())


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)