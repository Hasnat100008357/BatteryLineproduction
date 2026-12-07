from __future__ import annotations

import argparse
import os
import random
import time
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=False)


def main() -> None:
    parser = argparse.ArgumentParser(description="Send sample power-bank line telemetry to InfluxDB 2.x")
    parser.add_argument("--seconds", type=int, default=60, help="number of 1 Hz points to send")
    args = parser.parse_args()
    try:
        from influxdb_client import InfluxDBClient, Point, WritePrecision
    except ImportError:
        print("Install requirements with: pip3 install -r requirements.txt")
        return

    token = os.environ.get("INFLUXDB_ADMIN_TOKEN")
    if not token:
        parser.error("set INFLUXDB_ADMIN_TOKEN before sending telemetry")
    influx_url = os.environ.get("INFLUXDB_URL", "http://localhost:8086")
    influx_org = os.environ.get("INFLUXDB_ORG", "lecture")
    influx_bucket = os.environ.get("INFLUXDB_BUCKET", "factory")
    client = InfluxDBClient(url=influx_url, token=token, org=influx_org)
    write_api = client.write_api()
    temperature = 24.0
    shipped = 0
    rejects = 0
    states = ("Productive", "Standby", "Scheduled Downtime", "Unscheduled Downtime")
    try:
        for second in range(max(0, args.seconds)):
            temperature = min(35.0, max(24.0, temperature + random.uniform(-0.2, 0.4)))
            if second % 8 == 0:
                shipped += 1
            if second % 23 == 0 and second:
                rejects += 1
            state = "Productive" if temperature < 34.0 else "Unscheduled Downtime"
            point = Point("machine").tag("line", "A")
            point = point.field("temperature", temperature).field("temp_limit", 35.0)
            point = point.field("cooling_output", 1.0 if temperature >= 34.0 else 0.0)
            point = point.field("fault", temperature >= 35.0).field("parts_total", shipped + rejects)
            point = point.field("rejects", rejects).field("state", state)
            write_api.write(bucket=influx_bucket, org=influx_org, record=point, write_precision=WritePrecision.S)
            print("{} | {:.1f} C | {} | shipped {} | rejects {}".format(
                datetime.now(timezone.utc).isoformat(timespec="seconds"), temperature, state, shipped, rejects
            ))
            if second + 1 < args.seconds:
                time.sleep(1)
    finally:
        client.close()


if __name__ == "__main__":
    main()