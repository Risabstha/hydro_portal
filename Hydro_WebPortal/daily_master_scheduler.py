import os
import django
import schedule
import time
import subprocess
import sys
import argparse
from datetime import date, timedelta
from django.utils import timezone

# Set up Django environment
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'Hydro_WebPortal.settings')
django.setup()

from discharge_prediction.models import DischargeStation, ERA5Data
from discharge_prediction.era5_utils import ERA5Downloader


def load_env_file(path):
    """Load KEY=VALUE lines from a file into os.environ (non-destructive)."""
    if not path or not os.path.exists(path):
        return
    try:
        with open(path, 'r') as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith('#') or '=' not in line:
                    continue
                k, v = line.split('=', 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                # Do not overwrite existing env vars
                if k not in os.environ:
                    os.environ[k] = v
    except Exception:
        # keep this robust for systemd environments
        pass


def daily_era5_download():
    downloader = ERA5Downloader()
    delay_days = downloader.era5_delay_days
    today = date.today()
    target_date = today - timedelta(days=delay_days)
    stations = DischargeStation.objects.all()
    variables = ['2m_temperature', 'total_precipitation', '10m_u_component_of_wind', '10m_v_component_of_wind', 'specific_humidity']
    for station in stations:
        # Only download for the target_date (previous day, accounting for ERA5 delay)
        existing_data = ERA5Data.objects.filter(station=station, date=target_date).exists()
        if existing_data:
            print(f"[INFO] Data for {station.name} on {target_date} already exists, skipping.")
            continue
        try:
            print(f"[INFO] Downloading ERA5 data for {station.name} on {target_date}")
            era5_data = downloader.download_for_station(
                station=station,
                start_date=target_date,
                end_date=target_date,
                variables=variables
            )
            print(f"[DEBUG] Raw ERA5 data: {era5_data}")
            # Map and store as in management command
            if era5_data and all(isinstance(v, (int, float)) for v in era5_data.values()):
                mapped_data = {
                    '2m_temperature': era5_data.get('temperature_2m', 0.0),
                    'total_precipitation': era5_data.get('total_precipitation', 0.0),
                    '10m_u_component_of_wind': era5_data.get('u_component_10m', 0.0),
                    '10m_v_component_of_wind': era5_data.get('v_component_10m', 0.0),
                    'specific_humidity': era5_data.get('specific_humidity', 0.0),
                }
            elif era5_data and target_date.strftime('%Y-%m-%d') in era5_data:
                day_vars = era5_data[target_date.strftime('%Y-%m-%d')]
                mapped_data = {
                    '2m_temperature': day_vars.get('temperature_2m', 0.0),
                    'total_precipitation': day_vars.get('total_precipitation', 0.0),
                    '10m_u_component_of_wind': day_vars.get('u_component_10m', 0.0),
                    '10m_v_component_of_wind': day_vars.get('v_component_10m', 0.0),
                    'specific_humidity': day_vars.get('specific_humidity', 0.0),
                }
            else:
                print(f"[WARN] No valid data for {station.name} on {target_date}, skipping.")
                continue
            # Store in DB
            from django.db import transaction
            with transaction.atomic():
                era5_record, created = ERA5Data.objects.update_or_create(
                    station=station,
                    date=target_date,
                    defaults={
                        'temperature_2m': mapped_data.get('2m_temperature', 0.0),
                        'total_precipitation': mapped_data.get('total_precipitation', 0.0),
                        'u_component_10m': mapped_data.get('10m_u_component_of_wind', 0.0),
                        'v_component_10m': mapped_data.get('10m_v_component_of_wind', 0.0),
                        'specific_humidity': mapped_data.get('specific_humidity', 0.0),
                        'download_timestamp': timezone.now(),
                        'data_source': 'ERA5_CDS',
                        'is_complete': True,
                        'processing_status': 'processed'
                    }
                )
                print(f"[INFO] Stored ERA5 data for {station.name} on {target_date}")
        except Exception as e:
            print(f"[ERROR] Failed to download/store ERA5 data for {station.name} on {target_date}: {e}")


def run_daily_pipeline():
    python_exe = sys.executable  # Use current environment's Python
    print("[INFO] Starting daily ERA5 data download...")
    daily_era5_download()
    print("[INFO] ERA5 data download complete. Starting prediction sequence...")
    # call the prediction script located next to this file
    script_dir = os.path.dirname(os.path.abspath(__file__))
    autom_script = os.path.join(script_dir, 'automate_sequences_and_predictions.py')
    if os.path.exists(autom_script):
        subprocess.run([python_exe, autom_script], check=True)
    else:
        print(f"[WARN] Prediction script not found at {autom_script}, skipping prediction step.")
    print("[INFO] Prediction sequence complete.")


schedule.every().day.at("10:00").do(run_daily_pipeline)

def main():
    parser = argparse.ArgumentParser(description='Daily master scheduler for ERA5 download and predictions')
    parser.add_argument('--once', action='store_true', help='Run the pipeline once and exit (useful for systemd)')
    parser.add_argument('--env-file', default='/var/www/hydro/.env.systemd', help='Optional env file to load (KEY=VALUE)')
    args = parser.parse_args()

    # Load env file if present (useful for manual runs)
    load_env_file(args.env_file)

    if args.once:
        print("[INFO] Running one-shot pipeline run (--once)")
        run_daily_pipeline()
        print("[INFO] One-shot pipeline run complete.")
        return

    print("[INFO] Starting full daily pipeline scheduler...")
    # Run once immediately on startup
    print("[INFO] Running initial pipeline execution...")
    run_daily_pipeline()
    print("[INFO] Initial pipeline execution complete.")

    # Then run on schedule
    print("[INFO] Scheduler active, waiting for next scheduled time (daily)...")
    while True:
        schedule.run_pending()
        time.sleep(60)


if __name__ == "__main__":
    main()
