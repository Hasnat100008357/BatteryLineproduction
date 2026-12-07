# Lithium-Ion Power Bank Production Line

SRH Advanced Programming — Applied Mechatronics project: a Python simulation of a four-component 18650 power bank production line with an operator HMI, a simulated thermal interlock, InfluxDB telemetry, a Grafana dashboard, and an optional Flask/SQLite maintenance system.

## Project links

- **Project website:** <https://hasnat100008357.github.io/BatteryLineproduction/>
- **Source repository:** <https://github.com/Hasnat100008357/BatteryLineproduction>
- **Grafana dashboard:** <http://localhost:3000/d/battery-line/lithium-ion-power-bank-line> (available when the local Compose stack is running)

The website's `docs/` directory contains the GitHub Pages site and production-line animation. The complete application source and configuration are organized in this repository.

## Task 1 — Product and production-line concept

The product is a simulated portable lithium-ion power bank built from four component types: an 18650 cell, a nickel interconnect strip, a battery-management-system (BMS) board, and a protective enclosure. The line makes and inspects each component, buffers one accepted part of each type, assembles and spot-welds the four-part kit, performs a final discharge test, and packages and ships only accepted banks.

## Task 2 — Production-line program

The Python backend models component making, quality inspection, assembly, final testing, rejection, and shipment. Defective components or banks are explicitly marked with a reason and timestamp. The Tkinter HMI provides Start, Stop After Unit, and Reset Alarm controls, displays production state and faults, and shows station progress and activity. The HMI publishes machine telemetry to InfluxDB; the provisioned Grafana dashboard displays temperature, machine state, production count, and rejects.

## Production process

1. Make one of four component types: cell, nickel strip, BMS, or enclosure.
2. Inspect each component. The simulation marks defects with a reason and timestamp; rejected components are not binned and are remade.
3. Buffer one accepted component of each type, then pick the four parts as an assembly kit.
4. Simulate spot-weld and assembly. A defective assembly is rejected as a whole.
5. Run final inspection, which simulates a 2 A discharge load test. Only accepted banks proceed.
6. Package and ship passing power banks.

The model uses illustrative random failure probabilities (8% for component QC, 4% for assembly, and 4% for eligible final tests). These are simulation settings, not measured production data or real product specifications.

## Operator HMI and safety model

`hmi.py` provides Start, Stop After Unit, Reset Alarm, Cooling Boost, and Schedule Downtime controls; live station and machine state; per-operation progress; a moving station marker; a timestamped station activity table; assembled, shipped, reject, yield, and temperature metrics; a process diagram; and a rejection log. The line uses short visual station durations so operators can follow component making, QC, bin picking, assembly, final test, packaging, and shipping. Stop completes the current unit cycle before returning to standby.

The thermal controller is simulated in software. It raises a fault at 35 °C, automatically cools, and permits reset below 26 °C. It does not read physical sensors or control real equipment. The worker also schedules a 10-second electrode inspection pause after every five assembly attempts.

## Telemetry and dashboard

The HMI writes the latest machine sample to InfluxDB about once per second when configured. `producer.py` is a separate synthetic telemetry generator; it does not operate the production model. Grafana is provisioned with panels for temperature, machine state, production count, and rejects.

Telemetry fields include `temperature`, `temp_limit`, `cooling_output`, `fault`, `parts_total`, `rejects`, and `state`, tagged with `line=A`.

## Maintenance tracking

`cmms/` contains the Flask/SQLite CMMS. It tracks maintenance due dates, spare-parts inventory, completed work orders, and change history. Its initializer seeds example records for spot-welder electrodes, the cooling chiller, and the BMS test rig.

## Requirements

- Python 3.9 or newer (the project was tested with Python 3.9)
- Tkinter for the desktop HMI
- Docker Desktop and Docker Compose for InfluxDB and Grafana
- Packages listed in `requirements.txt`

## Run on macOS

Create local credentials from the example file and replace every `replace-with-...` value with your own unique values. Keep `.env` private; it is ignored by Git.

```bash
cp .env.example .env
```

Install the Python dependencies and start the telemetry services:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
docker compose up -d
```

To pass the same `.env` values to the Python applications, load them into the current terminal session:

```bash
set -a
source .env
set +a
```

Then run the desired application:

```bash
python prod.py                    # seeded five-shipment console simulation
python hmi.py                     # operator HMI
python producer.py --seconds 60   # separate synthetic telemetry demo
python cmms/cmms_init.py          # seed the CMMS database
python cmms/cmms_app.py           # maintenance web app at http://127.0.0.1:5000
python anim.py                    # generate powerbank_production_line.gif
```

The Grafana UI is at <http://localhost:3000>; InfluxDB is at <http://localhost:8086>. Choose a strong Grafana admin password in `.env`. The HMI still runs without `INFLUXDB_ADMIN_TOKEN`, but telemetry writing will be disabled.

## Repository contents

- Root Python files: production model, HMI, animation, and sample telemetry producer.
- `cmms/`: Flask application, SQLite schema/bootstrap, templates, and static assets.
- `docker-compose.yml`: InfluxDB and Grafana services.
- `grafana/`: provisioned datasource, dashboard provider, and dashboard JSON.
- `docs/`: project website and generated animation.
- `.github/workflows/pages.yml`: deployment workflow for GitHub Pages.

Virtual environments, Python caches, local `.env` credentials, and the generated SQLite database are intentionally excluded from version control.
