#!/usr/bin/env python3
"""
Django Management Command: download_era5_data.py
Automated ERA5 Data Download Pipeline

This command downloads ERA5 reanalysis data for discharge prediction stations,
updates station coordinates based on discharge information, and integrates with the Django application.

Usage:
    python manage.py download_era5_data --date-range 30 --variables all
    python manage.py download_era5_data --start-date 2024-01-01 --end-date 2024-01-31
    python manage.py download_era5_data --station-id 123 --force-update
"""
import os
import sys
import logging
from datetime import datetime, timedelta, date
from typing import List, Optional, Dict, Any
from pathlib import Path
import uuid
import json

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.conf import settings
from django.utils import timezone
from django.contrib.gis.geos import Point

from discharge_prediction.models import DischargeStation, ERA5Data, PipelineRun, DischargeRecord
from discharge_prediction.era5_utils import ERA5Downloader


class Command(BaseCommand):
    help = 'Download ERA5 data for discharge prediction stations'
    
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setup_logging()
        self.downloader = None
        self.pipeline_run = None
        
    def setup_logging(self):
        """Setup logging configuration for ERA5 download operations."""
        log_dir = Path(settings.BASE_DIR) / 'logs' / 'era5'
        log_dir.mkdir(parents=True, exist_ok=True)
        
        log_file = log_dir / f'era5_download_{datetime.now().strftime("%Y%m%d")}.log'
        
        logging.basicConfig(
            level=logging.INFO,
            format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
            handlers=[
                logging.FileHandler(log_file),
                logging.StreamHandler(sys.stdout)
            ]
        )
        self.logger = logging.getLogger(__name__)

    def add_arguments(self, parser):
        """Define command line arguments."""
        parser.add_argument('--start-date', type=str, help='Start date for ERA5 download (YYYY-MM-DD format)')
        parser.add_argument('--end-date', type=str, help='End date for ERA5 download (YYYY-MM-DD format)')
        parser.add_argument('--date-range', type=int, default=30, help='Number of days back from today to download (default: 30)')
        parser.add_argument('--station-id', type=str, help='Download data for specific station ID (UUID) only')
        parser.add_argument('--station-name', type=str, help='Download data for specific station name only')
        parser.add_argument('--variables', type=str, default='all', choices=['all', 'surface', 'pressure', 'temperature', 'precipitation', 'wind'], help='ERA5 variables to download')
        parser.add_argument('--force-update', action='store_true', help='Force re-download even if data already exists')
        parser.add_argument('--batch-size', type=int, default=10, help='Number of stations to process in parallel (default: 10)')
        parser.add_argument('--dry-run', action='store_true', help='Show what would be downloaded without actually downloading')
        parser.add_argument('--simulate', action='store_true', help='Use simulation mode to generate test data')

    def handle(self, *args, **options):
        """Main command execution."""
        try:
            self.logger.info("Starting ERA5 data download pipeline")
            
            # Create PipelineRun record
            self.pipeline_run = PipelineRun.objects.create(
                id=uuid.uuid4(),
                station_id=None,
                run_type='download_era5_data',
                target_date=date.today(),
                status='running',
                scheduled_time=timezone.now(),
                started_at=timezone.now(),
                log_messages=[]
            )
            
            # Initialize ERA5 downloader
            simulate_mode = options.get('simulate', False)
            self.downloader = ERA5Downloader(simulate_mode=simulate_mode)
            
            if simulate_mode:
                self.stdout.write(self.style.WARNING("SIMULATION MODE - Using generated test data"))
            
            # Parse date range with validation
            start_date, end_date = self.parse_date_range(options)
            
            # Get stations to process
            stations = self.get_stations(options)
            if options['station_id'] or options['station_name']:
                self.pipeline_run.station_id = stations[0].id
            
            # Get variables to download
            variables = self.get_variables(options)
            
            self.logger.info(f"Processing {len(stations)} stations from {start_date} to {end_date}")
            self.logger.info(f"Variables: {variables}")
            
            if options['dry_run']:
                self.dry_run_summary(stations, start_date, end_date, variables)
                self.pipeline_run.status = 'completed'
                self.pipeline_run.completed_at = timezone.now()
                self.pipeline_run.log_messages = json.dumps([f"Dry run: {len(stations)} stations, {start_date} to {end_date}"])
                self.pipeline_run.save()
                return
            
            # Download data for each station
            total_downloaded = 0
            total_errors = 0
            log_messages = []
            
            for station in stations:
                try:
                    downloaded_count = self.download_station_data(
                        station, start_date, end_date, variables, options
                    )
                    total_downloaded += downloaded_count
                    log_messages.append(f"Downloaded {downloaded_count} records for {station.name}")
                except Exception as e:
                    self.logger.error(f"Error processing station {station.name}: {str(e)}")
                    log_messages.append(f"Error for {station.name}: {str(e)}")
                    total_errors += 1
                    continue
            
            # Update PipelineRun
            self.pipeline_run.processed_records = total_downloaded
            self.pipeline_run.status = 'completed' if total_errors == 0 else 'failed'
            self.pipeline_run.completed_at = timezone.now()
            self.pipeline_run.log_messages = json.dumps(log_messages)
            self.pipeline_run.save()
            
            # Summary
            self.logger.info(f"Download complete: {total_downloaded} records downloaded, {total_errors} errors")
            self.stdout.write(self.style.SUCCESS(f'Successfully downloaded {total_downloaded} ERA5 records for {len(stations)} stations'))
            
        except Exception as e:
            self.logger.error(f"Fatal error in ERA5 download pipeline: {str(e)}")
            if self.pipeline_run:
                self.pipeline_run.status = 'failed'
                self.pipeline_run.log_messages = json.dumps([f"Fatal error: {str(e)}"])
                self.pipeline_run.completed_at = timezone.now()
                self.pipeline_run.save()
            raise CommandError(f"ERA5 download failed: {str(e)}")

    def parse_date_range(self, options) -> tuple:
        """Parse and validate date range options."""
        max_date = date.today() - timedelta(days=7)
        
        if options['start_date'] and options['end_date']:
            try:
                start_date = datetime.strptime(options['start_date'], '%Y-%m-%d').date()
                end_date = datetime.strptime(options['end_date'], '%Y-%m-%d').date()
            except ValueError:
                raise CommandError("Invalid date format. Use YYYY-MM-DD")
        elif options['start_date']:
            try:
                start_date = datetime.strptime(options['start_date'], '%Y-%m-%d').date()
                end_date = max_date
            except ValueError:
                raise CommandError("Invalid start date format. Use YYYY-MM-DD")
        else:
            end_date = max_date
            start_date = end_date - timedelta(days=options['date_range'] - 1)
        
        if start_date > end_date:
            raise CommandError("Start date must be before end date")
        
        if end_date > max_date:
            raise CommandError(f"End date {end_date} exceeds maximum allowed date {max_date} (ERA5 delay)")
        
        if start_date > max_date:
            raise CommandError(f"Start date {start_date} exceeds maximum allowed date {max_date} (ERA5 delay)")
        
        return start_date, end_date

    def get_stations(self, options) -> List[DischargeStation]:
        """Get stations to process based on command options."""
        if options['station_id']:
            try:
                station = DischargeStation.objects.get(id=options['station_id'])
                return [station]
            except DischargeStation.DoesNotExist:
                raise CommandError(f"Station with ID {options['station_id']} not found")
                
        elif options['station_name']:
            try:
                station = DischargeStation.objects.get(name__icontains=options['station_name'])
                return [station]
            except DischargeStation.DoesNotExist:
                raise CommandError(f"Station with name '{options['station_name']}' not found")
            except DischargeStation.MultipleObjectsReturned:
                stations = DischargeStation.objects.filter(name__icontains=options['station_name'])
                self.stdout.write("Multiple stations found:")
                for station in stations:
                    self.stdout.write(f"  - {station.id}: {station.name}")
                raise CommandError("Multiple stations found. Use --station-id for specific selection")
        
        stations = DischargeStation.objects.filter(is_active=True)
        if not stations.exists():
            raise CommandError("No active discharge stations found")
            
        return list(stations)

    def get_variables(self, options) -> List[str]:
        """Get ERA5 variables to download based on options."""
        variable_map = {
            'all': ['2m_temperature', 'total_precipitation', '10m_u_component_of_wind', 
                   '10m_v_component_of_wind', 'specific_humidity'],
            'surface': ['2m_temperature', 'total_precipitation', '10m_u_component_of_wind', 
                       '10m_v_component_of_wind'],
            'pressure': ['specific_humidity'],
            'temperature': ['2m_temperature'],
            'precipitation': ['total_precipitation'],
            'wind': ['10m_u_component_of_wind', '10m_v_component_of_wind']
        }
        
        return variable_map.get(options['variables'], variable_map['all'])

    def update_station_coordinates(self, station: DischargeStation, era5_data: Dict[str, Any]) -> None:
        """Update station latitude and longitude based on discharge information."""
        try:
            # Example: Update based on discharge data analysis (e.g., centroid of contributing area)
            # For now, keep existing coordinates or use ERA5 data metadata if available
            # This can be customized based on discharge information (e.g., from DischargeRecord)
            latest_discharge = DischargeRecord.objects.filter(station=station).order_by('-timestamp').first()
            if latest_discharge:
                # Placeholder: Adjust coordinates based on discharge metadata
                # Example: If discharge data includes a reference point, update here
                pass
            # Ensure location PointField matches latitude/longitude
            if station.latitude and station.longitude:
                station.location = Point(station.longitude, station.latitude, srid=4326)
                station.save()
                self.logger.info(f"Updated coordinates for {station.name}: ({station.latitude}, {station.longitude})")
        except Exception as e:
            self.logger.error(f"Error updating coordinates for {station.name}: {str(e)}")

    def download_station_data(self, station: DischargeStation, start_date, end_date, 
                            variables: List[str], options: Dict[str, Any]) -> int:
        """
        Download ERA5 data for a specific station and update coordinates.
        Enhanced: Logs raw data, skips aggregation if already daily, maps variable names.
        Adds extra logging for debugging zero-value and mapping issues.
        """
        longitude, latitude = station.location.coords
        self.logger.info(f"Processing station: {station.name} ({latitude}, {longitude})")
        downloaded_count = 0
        current_date = start_date
        while current_date <= end_date:
            if not options.get('force_update', False):
                existing_data = ERA5Data.objects.filter(
                    station=station,
                    date=current_date
                ).exists()
                if existing_data:
                    self.logger.debug(f"Data for {station.name} on {current_date} already exists, skipping")
                    current_date += timedelta(days=1)
                    continue
            try:
                era5_data = self.downloader.download_for_station(
                    station=station,
                    start_date=current_date,
                    end_date=current_date,
                    variables=variables
                )
                self.logger.info(f"Raw ERA5 data for {station.name} on {current_date}: {era5_data}")
                # If data is already daily (flat dict), skip aggregation
                if era5_data and all(isinstance(v, (int, float)) for v in era5_data.values()):
                    # Log keys and values for mapping
                    self.logger.info(f"Mapping keys from raw data: {list(era5_data.keys())}")
                    mapped_data = {
                        '2m_temperature': era5_data.get('t2m', 0.0),
                        'total_precipitation': era5_data.get('tp', 0.0),
                        '10m_u_component_of_wind': era5_data.get('u10', 0.0),
                        '10m_v_component_of_wind': era5_data.get('v10', 0.0),
                        'specific_humidity': era5_data.get('q', 0.0),
                    }
                    self.logger.info(f"Mapped daily data for {station.name} on {current_date}: {mapped_data}")
                    if self.is_valid_data(mapped_data):
                        stored_count = self.store_era5_data(station, mapped_data, current_date)
                        downloaded_count += stored_count
                        self.logger.info(f"Stored {stored_count} records for {station.name} on {current_date}")
                        self.logger.info(f"Stored DB values: temp={mapped_data['2m_temperature']}, precip={mapped_data['total_precipitation']}, u10={mapped_data['10m_u_component_of_wind']}, v10={mapped_data['10m_v_component_of_wind']}, q={mapped_data['specific_humidity']}")
                        self.update_station_coordinates(station, mapped_data)
                    else:
                        self.logger.warning(f"Invalid (all-zero) data for {station.name} on {current_date}, skipping save. Mapped: {mapped_data}")
                elif era5_data:
                    # Fallback: try mapping if data is a dict of dicts (date: {var: value})
                    self.logger.info(f"Attempting fallback mapping for {station.name} on {current_date}")
                    # If era5_data is like {'2025-04-20': {'t2m': ..., ...}}
                    if current_date.strftime('%Y-%m-%d') in era5_data:
                        day_vars = era5_data[current_date.strftime('%Y-%m-%d')]
                        # Support both advanced and fallback variable names
                        def get_var(*names):
                            for n in names:
                                v = day_vars.get(n)
                                if v is not None:
                                    return v
                            return 0.0

                        if 'q' in day_vars and day_vars['q'] is not None:
                            specific_humidity = day_vars['q']
                        elif 'specific_humidity' in day_vars and day_vars['specific_humidity'] is not None:
                            specific_humidity = day_vars['specific_humidity']
                        else:
                            specific_humidity = 0.0

                        mapped_data = {
                            '2m_temperature': get_var('t2m', 'temperature_2m'),
                            'total_precipitation': get_var('tp', 'total_precipitation'),
                            '10m_u_component_of_wind': get_var('u10', 'u_component_10m'),
                            '10m_v_component_of_wind': get_var('v10', 'v_component_10m'),
                            'specific_humidity': specific_humidity,
                        }
                        self.logger.info(f"Fallback mapped daily data for {station.name} on {current_date}: {mapped_data}")
                        if self.is_valid_data(mapped_data):
                            stored_count = self.store_era5_data(station, mapped_data, current_date)
                            downloaded_count += stored_count
                            self.logger.info(f"Stored {stored_count} records for {station.name} on {current_date}")
                            self.logger.info(f"Stored DB values: temp={mapped_data['2m_temperature']}, precip={mapped_data['total_precipitation']}, u10={mapped_data['10m_u_component_of_wind']}, v10={mapped_data['10m_v_component_of_wind']}, q={mapped_data['specific_humidity']}")
                            self.update_station_coordinates(station, mapped_data)
                        else:
                            self.logger.warning(f"Invalid (all-zero) data for {station.name} on {current_date}, skipping save. Fallback mapped: {mapped_data}")
                    else:
                        self.logger.warning(f"No fallback data for {station.name} on {current_date}: {era5_data}")
                else:
                    self.logger.warning(f"No data returned for {station.name} on {current_date}")
            except Exception as e:
                self.logger.error(f"Error downloading data for {station.name} on {current_date}: {str(e)}")
                self.logger.error(f"Exception type: {type(e).__name__}")
                import traceback
                self.logger.error(f"Full traceback: {traceback.format_exc()}")
                pass
            current_date += timedelta(days=1)
        return downloaded_count

    def aggregate_to_daily(self, era5_data: Dict[str, Any]) -> Dict[str, float]:
        """Aggregate hourly ERA5 data to daily averages."""
        daily_data = {}
        
        for variable, hourly_values in era5_data.items():
            if isinstance(hourly_values, dict) and hourly_values:
                values = list(hourly_values.values())
                if values:
                    if variable == 'total_precipitation':
                        daily_data[variable] = sum(values)
                    else:
                        daily_data[variable] = sum(values) / len(values)
                else:
                    daily_data[variable] = 0.0
            elif isinstance(hourly_values, (int, float)):
                daily_data[variable] = hourly_values
            else:
                daily_data[variable] = 0.0
                
        return daily_data

    def is_valid_data(self, data: Dict[str, float]) -> bool:
        """Validate if daily data has non-zero values."""
        values = list(data.values())
        if all(v == 0.0 or v is None for v in values):
            return False
        return True

    def store_era5_data(self, station: DischargeStation, era5_data: Dict[str, Any], 
                       date) -> int:
        """Store downloaded ERA5 data in the database."""
        stored_count = 0
        
        try:
            with transaction.atomic():
                era5_record, created = ERA5Data.objects.update_or_create(
                    station=station,
                    date=date,
                    defaults={
                        'temperature_2m': era5_data.get('2m_temperature', 0.0),
                        'total_precipitation': era5_data.get('total_precipitation', 0.0),
                        'u_component_10m': era5_data.get('10m_u_component_of_wind', 0.0),
                        'v_component_10m': era5_data.get('10m_v_component_of_wind', 0.0),
                        'specific_humidity': era5_data.get('specific_humidity', 0.0),
                        'download_timestamp': timezone.now(),
                        'data_source': 'ERA5_CDS' if not self.downloader.simulate_mode else 'ERA5_Simulated',
                        'is_complete': True,
                        'processing_status': 'processed'
                    }
                )
                
                if created:
                    self.logger.debug(f"Created new ERA5 record for {station.name} on {date}")
                    stored_count = 1
                else:
                    self.logger.debug(f"Updated existing ERA5 record for {station.name} on {date}")
                    stored_count = 1
                    
        except Exception as e:
            self.logger.error(f"Error storing ERA5 data: {str(e)}")
            raise
            
        return stored_count

    def dry_run_summary(self, stations, start_date, end_date, variables):
        """Show what would be downloaded in dry run mode."""
        total_days = (end_date - start_date).days + 1
        total_records = len(stations) * total_days
        
        self.stdout.write(self.style.WARNING("DRY RUN MODE - No data will be downloaded"))
        self.stdout.write(f"Stations to process: {len(stations)}")
        self.stdout.write(f"Date range: {start_date} to {end_date} ({total_days} days)")
        self.stdout.write(f"Variables: {', '.join(variables)}")
        self.stdout.write(f"Estimated records: {total_records}")
        
        self.stdout.write("\nStations:")
        for station in stations:
            longitude, latitude = station.location.coords
            self.stdout.write(f"  - {station.id}: {station.name} ({latitude}, {longitude})")