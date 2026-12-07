from __future__ import annotations

from datetime import date, timedelta

from cmms_database import connect, initialize, log_change


ASSETS = (
    ("BAT-WELD-001", "Spot Welder Copper Electrodes", 30, "Inspect electrode tips for mushrooming and pitting. Dress or replace both tips as a matched set, verify force, then make and peel-test sample welds."),
    ("BAT-COOL-001", "Active Cooling Chiller Unit", 90, "Check coolant level and concentration. Clean the heat exchanger and intake filter, inspect hoses for leaks, then verify coolant flow and supply temperature."),
    ("BAT-TEST-001", "BMS End-of-Line Test Rig", 60, "Verify calibrated voltage and current meters. Run known-good reference pack checks for undervoltage, overcurrent trip, and 2A discharge; record results and calibration due date."),
)
PARTS = (
    ("WELD-CU-06", "Copper electrode tip pair", "BAT-WELD-001", 4, 2),
    ("COOL-FLT-10", "Chiller intake filter", "BAT-COOL-001", 3, 1),
    ("TEST-FUSE-02", "Rig calibration fuse 2A", "BAT-TEST-001", 6, 2),
)


def main() -> None:
    initialize()
    today = date.today()
    with connect() as connection:
        for index, (tag, name, interval, instructions) in enumerate(ASSETS):
            elapsed_days = interval + 3 if index == 0 else interval - (index * 8 + 4)
            last_service = (today - timedelta(days=elapsed_days)).isoformat()
            existing = connection.execute("SELECT 1 FROM assets WHERE asset_tag = ?", (tag,)).fetchone()
            connection.execute(
                "INSERT OR IGNORE INTO assets (asset_tag, name, interval_days, last_service, instructions) VALUES (?, ?, ?, ?, ?)",
                (tag, name, interval, last_service, instructions),
            )
            if existing is None:
                log_change(connection, tag, "Asset seeded", name)
        for part in PARTS:
            existing = connection.execute("SELECT 1 FROM parts WHERE part_number = ?", (part[0],)).fetchone()
            connection.execute(
                "INSERT OR IGNORE INTO parts (part_number, name, asset_tag, on_hand, reorder_level) VALUES (?, ?, ?, ?, ?)",
                part,
            )
            if existing is None:
                log_change(connection, part[0], "Part stocked", "Initial stock: {}".format(part[3]))
    print("CMMS database initialized with 3 assets and maintenance parts.")


if __name__ == "__main__":
    main()