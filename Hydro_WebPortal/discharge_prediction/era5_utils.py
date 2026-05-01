"""
Utilities for ERA5 data download and processing
Integrated with proven surface/pressure download logic
"""
import os
import requests
import numpy as np
import pandas as pd
from datetime import datetime, timedelta, date
from django.conf import settings
from django.utils import timezone
from .models import ERA5Data, DischargeStation, PipelineRun
import logging, zipfile

try:
    import xarray as xr
except ImportError:
    xr = None
try:
    import cdsapi
except ImportError:
    cdsapi = None
try:
    from tqdm import tqdm
except ImportError:
    tqdm = None

logger = logging.getLogger(__name__)

class ERA5Downloader:
    def __init__(self, simulate_mode=False, *args, **kwargs):
        self.simulate_mode = simulate_mode
        self.model_features = ['t2m', 'u10', 'v10', 'tp', 'q']
        self.surface_variables = [
            '2m_temperature',
            '10m_u_component_of_wind',
            '10m_v_component_of_wind',
            'total_precipitation'
        ]
        self.pressure_variables = ['specific_humidity']
        self.era5_delay_days = 7
        self.min_data_completeness = 0.9
        self.debug_mode = True
        self.max_retries = kwargs.get('max_retries', 3)
        self.retry_delay = kwargs.get('retry_delay', 10)
        self.surface_only = False
        # Try to load CDS API key from environment variable
        self.api_key = os.environ.get('CDSAPI_KEY')
        # If not found, try to load from .cdsapirc file in home directory
        if not self.api_key:
            cdsa_path = os.path.expanduser('~/.cdsapirc')
            if os.path.exists(cdsa_path):
                with open(cdsa_path, 'r') as f:
                    for line in f:
                        if 'key:' in line:
                            self.api_key = line.split('key:')[1].strip()
                            break
        if not self.api_key:
            self.api_key = None
        if cdsapi:
            self.cds_client = cdsapi.Client()
        else:
            self.cds_client = None
    def preprocess_and_merge_netcdf_files(self, surface_file, pressure_file, station_lat, station_lon):
        """
        Preprocess NetCDF files: unzip, interpolate, aggregate, extract point, and merge surface/pressure data.
        Returns merged daily DataFrame with columns: valid_time, t2m, u10, v10, tp, q (if available)
        """
        import tempfile
        import shutil
        logger.info(f"[preprocess_and_merge_netcdf_files] surface_file: {surface_file}, pressure_file: {pressure_file}, lat: {station_lat}, lon: {station_lon}")
        # Step 1: Unzip if needed
        def _unzip_if_needed(nc_path):
            if zipfile.is_zipfile(nc_path):
                with zipfile.ZipFile(nc_path, 'r') as zip_ref:
                    with tempfile.NamedTemporaryFile(suffix='.nc', delete=False) as tmp_nc:
                        zip_ref.extract('data_0.nc', path=os.path.dirname(tmp_nc.name))
                        extracted = os.path.join(os.path.dirname(tmp_nc.name), 'data_0.nc')
                        shutil.move(extracted, tmp_nc.name)
                        return tmp_nc.name
            return nc_path

        surface_nc = _unzip_if_needed(surface_file) if surface_file else None
        pressure_nc = _unzip_if_needed(pressure_file) if pressure_file else None
        logger.info(f"[preprocess_and_merge_netcdf_files] surface_nc: {surface_nc}, pressure_nc: {pressure_nc}")

        # Step 2: Interpolate pressure to surface grid (if both exist)
        # if surface_nc and pressure_nc:
        #     ds_land = xr.open_dataset(surface_nc, engine='netcdf4')
        #     ds_q = xr.open_dataset(pressure_nc, engine='netcdf4')
        #     logger.info(f"[preprocess_and_merge_netcdf_files] ds_land vars: {list(ds_land.data_vars)}, ds_q vars: {list(ds_q.data_vars)}")
        #     if 'q' not in ds_q.data_vars:
        #         logger.warning(f"[preprocess_and_merge_netcdf_files] 'q' not found in pressure NetCDF variables: {list(ds_q.data_vars)}")
        #     # Interpolate q to surface grid
        #     q_interp = ds_q['q'].interp(latitude=ds_land.latitude, longitude=ds_land.longitude, method='linear')
        #     # Save interpolated q to temp file
        #     with tempfile.NamedTemporaryFile(suffix='.nc', delete=False) as tmp_interp:
        #         q_interp.to_netcdf(tmp_interp.name)
        #         interp_nc = tmp_interp.name
        #     ds_q.close()
        #     pressure_nc = interp_nc
        # else:
        ds_land = xr.open_dataset(surface_nc, engine='netcdf4') if surface_nc else None

        # Step 3: Aggregate to daily (surface)
        ds_land_point = ds_land.sel(latitude=station_lat, longitude=station_lon, method='nearest')
        logger.info(f"[preprocess_and_merge_netcdf_files] ds_land_point vars: {list(ds_land_point.data_vars)}")
        ds_land_daily = xr.Dataset()
        for var in ds_land_point.data_vars:
            logger.info(f"[preprocess_and_merge_netcdf_files] Aggregating variable: {var}")
            try:
                if var == 'tp':
                    ds_land_daily[var] = ds_land_point[var].resample(valid_time='1D').sum()
                else:
                    ds_land_daily[var] = ds_land_point[var].resample(valid_time='1D').mean()
            except Exception as e:
                logger.error(f"[preprocess_and_merge_netcdf_files] Error aggregating {var}: {e}")
        df_land = ds_land_daily.to_dataframe().reset_index()
        logger.info(f"[preprocess_and_merge_netcdf_files] df_land head: {df_land.head()}")
        ds_land.close()

        # Step 3b: Aggregate to daily (pressure, interpolated)
        if pressure_nc:
            ds_q = xr.open_dataset(pressure_nc, engine='netcdf4')
            logger.info(f"[preprocess_and_merge_netcdf_files] ds_q vars: {list(ds_q.data_vars)}")
            if 'q' in ds_q.data_vars:
                logger.info(f"[preprocess_and_merge_netcdf_files] Sample q values: {ds_q['q'].values.flatten()[:10]}")
            else:
                logger.warning(f"[preprocess_and_merge_netcdf_files] 'q' variable not found in pressure file!")
            ds_q_point = ds_q.sel(latitude=station_lat, longitude=station_lon, method='nearest')
            ds_q_daily = xr.Dataset()
            for var in ds_q_point.data_vars:
                logger.info(f"[preprocess_and_merge_netcdf_files] Aggregating pressure variable: {var}")
                try:
                    ds_q_daily[var] = ds_q_point[var].resample(valid_time='1D').mean()
                except Exception as e:
                    logger.error(f"[preprocess_and_merge_netcdf_files] Error aggregating pressure {var}: {e}")
            df_q = ds_q_daily.to_dataframe().reset_index()
            logger.info(f"[preprocess_and_merge_netcdf_files] df_q head: {df_q.head()}")
            ds_q.close()
        else:
            df_q = None

        # Step 4: Merge on valid_time
        if df_q is not None and 'q' in df_q.columns:
            merged = pd.merge(df_land, df_q[['valid_time', 'q']], on='valid_time', how='inner')
            logger.info(f"[preprocess_and_merge_netcdf_files] Merged df head after merge:\n{merged.head()}")
        else:
            merged = df_land
            logger.warning(f"[preprocess_and_merge_netcdf_files] No pressure data merged. df_q: {df_q}")

        # Step 5: Clean up temp files
        for f in [surface_nc, pressure_nc]:
            if f and f not in [surface_file, pressure_file] and os.path.exists(f):
                os.unlink(f)

        # Final: Drop rows with missing valid_time or all-NaN features
        try:
            merged['valid_time'] = pd.to_datetime(merged['valid_time'], errors='coerce')
        except Exception as e:
            logger.error(f"[preprocess_and_merge_netcdf_files] Error parsing valid_time: {e}")
        merged = merged.dropna(subset=['valid_time'])
        # Only use .dt if column is datetime64
        if pd.api.types.is_datetime64_any_dtype(merged['valid_time']):
            merged['valid_time'] = merged['valid_time'].dt.date
        else:
            logger.error("valid_time column is not datetime after conversion!")
        feature_cols = ['t2m', 'u10', 'v10', 'tp']
        if 'q' in merged.columns:
            feature_cols.append('q')
        merged = merged.dropna(subset=feature_cols, how='all')
        logger.info(f"[preprocess_and_merge_netcdf_files] Final merged df head: {merged.head()}")
        return merged
    # Duplicate __init__ removed. All initialization is handled in the main constructor above.

    def download_for_station(self, station, start_date, end_date, variables=None):
        """
        Download ERA5 data for a station over a date range
        """
        if not cdsapi:
            raise ImportError("cdsapi is required for ERA5 downloads")

        # Ensure variables are defined
        if not variables:
            variables = list(self.model_features)  # copy to avoid mutating class var

        # Always include q for pressure
        if 'q' not in variables:
            variables.append('q')

        # Check date constraints
        max_date = date.today() - timedelta(days=self.era5_delay_days)
        if end_date > max_date:
            logger.error(f"Cannot download data beyond {max_date} (ERA5 delay: {self.era5_delay_days} days)")
            raise ValueError(f"End date {end_date} exceeds maximum allowed date {max_date}")

        if start_date > end_date:
            raise ValueError(f"Start date {start_date} is after end date {end_date}")

        # Handle era5_download_area as method or attribute
        try:
            if callable(getattr(station, 'era5_download_area', None)):
                area = station.era5_download_area()
            else:
                area = getattr(station, 'era5_download_area', None)
            if not (isinstance(area, list) and len(area) == 4):
                raise ValueError(f"Invalid era5_download_area for {station.name}: {area}")
        except Exception as e:
            logger.error(f"Station {station.name} missing valid era5_download_area: {e}")
            raise

        logger.info(f"Downloading ERA5 data for {station.name} "
                    f"from {start_date} to {end_date} with area {area}")

        data = {}
        current_date = start_date

        while current_date <= end_date:
            month_end = min(end_date, current_date + timedelta(days=30))

            surface_data = {}
            for filename in os.listdir(surface_dir):
                if filename.startswith('era5_land_') and (filename.endswith('.nc') or filename.endswith('.zip')):
                    filepath = os.path.join(surface_dir, filename)
                    try:
                        # Handle zipped NetCDF files
                        if filename.endswith('.zip'):
                            import zipfile
                            with zipfile.ZipFile(filepath, 'r') as zip_ref:
                                nc_files = [f for f in zip_ref.namelist() if f.endswith('.nc')]
                                if not nc_files:
                                    logger.error(f"No NetCDF file found in zip: {filename}")
                                    continue
                                with zip_ref.open(nc_files[0]) as nc_file:
                                    import tempfile
                                    with tempfile.NamedTemporaryFile(suffix='.nc', delete=False) as tmp_nc:
                                        tmp_nc.write(nc_file.read())
                                        nc_path = tmp_nc.name
                        else:
                            nc_path = filepath
                        ds = xr.open_dataset(nc_path, engine='netcdf4')
                        daily_ds = xr.Dataset()
                        for var in ['t2m', 'u10', 'v10']:
                            if var in ds.data_vars:
                                daily_ds[var] = ds[var].resample(valid_time='1D').mean()
                        if 'tp' in ds.data_vars:
                            daily_ds['tp'] = ds['tp'].resample(valid_time='1D').sum()
                        df = daily_ds.to_dataframe().reset_index()
                        for _, row in df.iterrows():
                            date_key = row['valid_time'].date()
                            if start_date <= date_key <= end_date:
                                if date_key not in surface_data:
                                    surface_data[date_key] = {}
                                surface_data[date_key].update({
                                    't2m': row.get('t2m', np.nan),
                                    'u10': row.get('u10', np.nan),
                                    'v10': row.get('v10', np.nan),
                                    'tp': row.get('tp', np.nan)
                                })
                        ds.close()
                        # Clean up temp file if used
                        if filename.endswith('.zip'):
                            import os
                            os.unlink(nc_path)
                    except Exception as e:
                        logger.error(f"Error processing surface file {filename}: {e}")
            return surface_data
    def download_for_area(self, area, start_date, end_date, variables=None, station=None):
        """
        Download ERA5 data for a specific area [North, West, South, East] using the same logic as management command.
        If station is provided, use download_era5_data for full database update and file handling.
        """
        if self.simulate_mode:
            center_lat = (area[0] + area[2]) / 2
            center_lon = (area[1] + area[3]) / 2
            return self._simulate_coordinate_data(center_lat, center_lon, start_date, end_date, variables)
        if not self.api_key:
            raise Exception("No CDS API key found. Real ERA5 data download requires valid API key.")
        if station is not None:
            # Use the same logic as management command
            return self.download_era5_data(station, start_date, end_date)
        # Fallback: legacy logic if no station object
        if variables is None:
            variables = self.surface_variables + self.pressure_variables
        surface_vars = [var for var in variables if var in self.surface_variables]
        pressure_vars = [var for var in variables if var in self.pressure_variables]
        combined_data = {}
        if surface_vars:
            surface_data = self._download_surface_data_for_area(area, start_date, end_date, surface_vars)
            combined_data.update(surface_data)
        if pressure_vars:
            pressure_data = self._download_pressure_data_for_area(area, start_date, end_date, pressure_vars)
            combined_data.update(pressure_data)
        return combined_data
    
    def download_for_coordinates(self, latitude, longitude, start_date, end_date, variables=None):
        """
        Download ERA5 data for specific coordinates and date range
        """
        if self.simulate_mode:
            return self._simulate_coordinate_data(latitude, longitude, start_date, end_date, variables)
        
        if not self.api_key:
            raise Exception("No CDS API key found. Real ERA5 data download requires valid API key.")
        
        if variables is None:
            variables = self.surface_variables + self.pressure_variables
        
        area = [
            latitude + self.bbox_buffer,
            longitude - self.bbox_buffer,
            latitude - self.bbox_buffer,
            longitude + self.bbox_buffer
        ]
        
        return self._download_and_process_daily_era5(area, start_date, end_date, variables, latitude, longitude)
    
    def _download_and_process_daily_era5(self, area, start_date, end_date, variables, latitude, longitude):
        """
        Download and process ERA5 data for a date range in batches
        """
        try:
            all_data = {}
            surface_vars = [var for var in variables if var in self.surface_variables]
            pressure_vars = [var for var in variables if var in self.pressure_variables]
            
            # Batch by months to reduce API calls
            date_ranges = pd.date_range(start=start_date, end=end_date, freq='ME')
            if date_ranges[-1] < end_date:
                date_ranges = date_ranges.append(pd.Index([end_date]))
            
            progress = tqdm(date_ranges[:-1], desc="Processing ERA5 months") if tqdm else date_ranges[:-1]
            for start in progress:
                batch_end = min(start + pd.offsets.MonthEnd(0), end_date)
                if start > batch_end:
                    continue
                
                logger.info(f"Processing ERA5 data from {start} to {batch_end}")
                
                surface_file = None
                if surface_vars:
                    surface_file = self._download_single_day_surface(area, start, batch_end, surface_vars)
                
                pressure_file = None
                if pressure_vars:
                    pressure_file = self._download_single_day_pressure(area, start, batch_end, pressure_vars)
                
                day_data = self._process_daily_era5_data(
                    surface_file=surface_file,
                    pressure_file=pressure_file,
                    start_date=start,
                    end_date=batch_end,
                    station_lat=latitude,
                    station_lon=longitude
                )
                
                all_data.update(day_data)
                
                if surface_file:
                    os.unlink(surface_file)
                if pressure_file:
                    os.unlink(pressure_file)
            
            return all_data
            
        except Exception as e:
            logger.error(f"Error in daily ERA5 download and processing: {e}")
            raise
    
    def _download_single_day_surface(self, area, start_date, end_date, variables):
        """Download surface data for a date range"""
        try:
            year_list = sorted(set(pd.date_range(start_date, end_date).year))
            month_list = sorted(set(pd.date_range(start_date, end_date).month))
            day_list = sorted(set(pd.date_range(start_date, end_date).day))
            hours = [f"{h:02d}:00" for h in range(24)]
            
            request = {
                "variable": variables,
                "year": [str(y) for y in year_list],
                "month": [f"{m:02d}" for m in month_list],
                "day": [f"{d:02d}" for d in day_list],
                "time": hours,
                "data_format": "netcdf",
                "area": area,
            }
            
            import tempfile
            with tempfile.NamedTemporaryFile(suffix='.nc', delete=False) as tmp_file:
                tmp_filename = tmp_file.name
            
            retry_count = 0
            while retry_count < self.max_retries:
                try:
                    logger.info(f"Downloading surface data for {start_date} to {end_date} to: {tmp_filename}")
                    self.cds_client.retrieve("reanalysis-era5-land", request, tmp_filename)
                    file_size = os.path.getsize(tmp_filename)
                    logger.info(f"Downloaded surface file size: {file_size} bytes")
                    return tmp_filename
                except Exception as e:
                    retry_count += 1
                    if retry_count >= self.max_retries:
                        raise e
                    logger.warning(f"Surface download attempt {retry_count} failed, retrying in {self.retry_delay}s...")
                    import time
                    time.sleep(self.retry_delay)
                    
        except Exception as e:
            logger.error(f"Error downloading surface data for {start_date} to {end_date}: {e}")
            raise
    
    def _download_single_day_pressure(self, station, start_date, end_date, variables):
        """Download pressure data for a date range"""
        try:
            year_list = sorted(set(pd.date_range(start_date, end_date).year))
            month_list = sorted(set(pd.date_range(start_date, end_date).month))
            day_list = sorted(set(pd.date_range(start_date, end_date).day))
            hours = [f"{h:02d}:00" for h in range(24)]
            
            lat = station.latitude if hasattr(station, "latitude") else station[0]
            lon = station.longitude if hasattr(station, "longitude") else station[1]

            bbox_buffer = 0.25
            area = None
            if hasattr(station, "era5_download_area"):
                station_area = station.era5_download_area
                if isinstance(station_area, (list, tuple)) and len(station_area) == 4:
                    north, west, south, east = station_area
                    if north != south and west != east:
                        area = [north, west, south, east]

            if area is None:
                area = [
                    lat + bbox_buffer,
                    lon - bbox_buffer,
                    lat - bbox_buffer,
                    lon + bbox_buffer,
                ]

            request = {
                "product_type": "reanalysis",
                "variable": variables,
                "pressure_level": ["925"],
                "year": [str(y) for y in year_list],
                "month": [f"{m:02d}" for m in month_list],
                "day": [f"{d:02d}" for d in day_list],
                "time": hours,
                "data_format": "netcdf",
                "area": area,
            }
            
            import tempfile
            with tempfile.NamedTemporaryFile(suffix='.nc', delete=False) as tmp_file:
                tmp_filename = tmp_file.name
            
            retry_count = 0
            while retry_count < self.max_retries:
                try:
                    logger.info(f"Downloading pressure data for {start_date} to {end_date} to: {tmp_filename}")
                    self.cds_client.retrieve("reanalysis-era5-pressure-levels", request, tmp_filename)
                    file_size = os.path.getsize(tmp_filename)
                    logger.info(f"Downloaded pressure file size: {file_size} bytes")
                    return tmp_filename
                except Exception as e:
                    retry_count += 1
                    if retry_count >= self.max_retries:
                        raise e
                    logger.warning(f"Pressure download attempt {retry_count} failed, retrying in {self.retry_delay}s...")
                    import time
                    time.sleep(self.retry_delay)
                    
        except Exception as e:
            logger.error(f"Error downloading pressure data for {start_date} to {end_date}: {e}")
            raise


    def _process_daily_era5_data(self, surface_file, pressure_file, start_date, end_date, station_lat, station_lon):
        """
        Process ERA5 data: extract ZIP, normalize time coords, interpolate, aggregate daily,
        and merge surface + pressure variables.
        """
        if not xr:
            raise ImportError("xarray is required for ERA5 processing")

        try:
            import zipfile
            import tempfile

            # -------------------
            # Helper: Normalize time coords
            # -------------------
            def _normalize_time(ds):
                if "valid_time" in ds.coords and "time" not in ds.coords:
                    ds = ds.rename({"valid_time": "time"})
                if not np.issubdtype(ds["time"].dtype, np.datetime64):
                    ds["time"] = pd.to_datetime(ds["time"].values)
                return ds

            # -------------------
            # Handle surface file (zip vs nc)
            # -------------------
            if surface_file and zipfile.is_zipfile(surface_file):
                logger.info(f"Extracting surface ZIP file: {surface_file}")
                with tempfile.NamedTemporaryFile(suffix=".nc", delete=False) as tmp_surface:
                    extracted_surface_file = tmp_surface.name
                with zipfile.ZipFile(surface_file, "r") as zip_ref:
                    try:
                        with zip_ref.open("data_0.nc") as source_file:
                            with open(extracted_surface_file, "wb") as target_file:
                                target_file.write(source_file.read())
                                logger.info(f"Extracted surface data to: {extracted_surface_file}")
                    except KeyError:
                        logger.error(f"'data_0.nc' not found in {surface_file}")
                        return {}
            else:
                extracted_surface_file = surface_file

            logger.info(f"Loading surface data from: {extracted_surface_file}")


            # All NetCDF-dependent code is inside the context manager, so file is closed before deletion
            with xr.open_dataset(extracted_surface_file, engine="netcdf4") as ds_land:
                ds_land = _normalize_time(ds_land)
                ds_land_point = ds_land.sel(latitude=station_lat, longitude=station_lon, method="nearest")
                logger.info(f"Variables at selected grid point: {list(ds_land_point.data_vars)}")
                for var in ds_land_point.data_vars:
                    arr = ds_land_point[var]
                    logger.info(f"Sample values for {var}: {arr.values.flatten()[:5]}")

                ds_q_point = None
                if pressure_file:
                    logger.info(f"Loading pressure data from: {pressure_file}")
                    with xr.open_dataset(pressure_file, engine="netcdf4") as ds_q:
                        ds_q = _normalize_time(ds_q)
                        if "q" in ds_q.data_vars:
                            var_name = "q"
                        elif "specific_humidity" in ds_q.data_vars:
                            var_name = "specific_humidity"
                        else:
                            var_name = None
                            logger.warning(f"No 'q' or 'specific_humidity' found in {pressure_file}")
                        if var_name:
                            ds_q_point = ds_q[var_name].sel(latitude=station_lat, longitude=station_lon, method="nearest")
                            logger.info(f"Selected nearest point for pressure data using variable '{var_name}'")

                ds_land_daily = xr.Dataset()
                for var in ds_land_point.data_vars:
                    if var == "tp":
                        ds_land_daily[var] = ds_land_point[var].resample(time="1D").sum()
                    else:
                        ds_land_daily[var] = ds_land_point[var].resample(time="1D").mean()

                if ds_q_point is not None:
                    ds_q_daily = ds_q_point.resample(time="1D").mean()
                    ds_q_daily = ds_q_daily.to_dataset(name="q")
                    logger.info(f"Aggregated pressure data: {ds_q_daily['q'].values[:5]}")
                else:
                    ds_q_daily = None


                df_land = ds_land_daily.to_dataframe().reset_index().copy()
                if ds_q_daily is not None:
                    df_q = ds_q_daily.to_dataframe().reset_index().copy()
                    merged = pd.merge(df_land, df_q[["time", "q"]], on="time", how="inner")
                else:
                    merged = df_land.copy()

                merged["time"] = pd.to_datetime(merged["time"], errors="coerce")
                merged = merged.dropna(subset=["time"])
                merged["date"] = merged["time"].dt.date

                result_data = {}
                for _, row in merged.iterrows():
                    date_str = row["date"].strftime("%Y-%m-%d")
                    logger.info(f"Row for {date_str}: t2m={row.get('t2m')}, tp={row.get('tp')}, u10={row.get('u10')}, v10={row.get('v10')}, q={row.get('q')}")
                    specific_humidity_value = float(row["q"]) if "q" in row and not pd.isna(row["q"]) else None
                    logger.info(f"Mapping specific_humidity for {date_str}: {specific_humidity_value}")
                    data = {
                        "temperature_2m": float(row["t2m"]) if "t2m" in row and not pd.isna(row["t2m"]) else None,
                        "total_precipitation": float(row["tp"]) if "tp" in row and not pd.isna(row["tp"]) else None,
                        "u_component_10m": float(row["u10"]) if "u10" in row and not pd.isna(row["u10"]) else None,
                        "v_component_10m": float(row["v10"]) if "v10" in row and not pd.isna(row["v10"]) else None,
                        "specific_humidity": specific_humidity_value,
                        "is_complete": True,
                    }
                    if all(v is None or v == 0.0 for v in list(data.values())[:-1]):
                        logger.warning(f"Invalid data for {date_str}: all values zero/null")
                        data["is_complete"] = False
                    result_data[date_str] = data

            if extracted_surface_file != surface_file:
                os.unlink(extracted_surface_file)

            logger.info(f"Successfully processed daily ERA5 data for {start_date} to {end_date}")
            return result_data

        except Exception as e:
            logger.error(f"Error in advanced ERA5 processing: {e}")
            return self._process_netcdf_file_simple(surface_file or pressure_file, start_date, end_date)


    def _process_netcdf_file_simple(self, filename, start_date, end_date):
                """Process NetCDF file and extract daily data for date range"""
                if not xr:
                    raise ImportError("xarray is required for ERA5 processing")
                
                try:
                    import zipfile
                    import glob
                    import tempfile
                    
                    actual_nc_file = filename
                    if zipfile.is_zipfile(filename):
                        logger.info(f"Downloaded file is a ZIP, extracting...")
                        with zipfile.ZipFile(filename, 'r') as zip_ref:
                            extract_dir = tempfile.mkdtemp()
                            zip_ref.extractall(extract_dir)
                            nc_files = glob.glob(os.path.join(extract_dir, "*.nc"))
                            if nc_files:
                                actual_nc_file = nc_files[0]
                                logger.info(f"Found NetCDF file: {actual_nc_file}")
                            else:
                                raise ValueError("No NetCDF file found in downloaded ZIP")
                    
                    if not os.path.exists(actual_nc_file):
                        raise FileNotFoundError(f"NetCDF file not found: {actual_nc_file}")
                    
                    file_size = os.path.getsize(actual_nc_file)
                    if file_size == 0:
                        raise ValueError(f"Downloaded NetCDF file is empty: {actual_nc_file}")
                    
                    logger.info(f"Processing NetCDF file: {actual_nc_file} (size: {file_size} bytes)")
                    
                    try:
                        ds = xr.open_dataset(actual_nc_file, engine='netcdf4')
                        logger.info("Successfully opened with netcdf4 engine")
                    except:
                        try:
                            ds = xr.open_dataset(actual_nc_file, engine='h5netcdf')
                            logger.info("Successfully opened with h5netcdf engine")
                        except:
                            ds = xr.open_dataset(actual_nc_file)
                            logger.info("Successfully opened with default engine")
                    
                    result_data = {}
                    time_dim = next((dim for dim in ds.dims if 'time' in dim.lower()), None)
                    if time_dim is None:
                        raise ValueError(f"No time dimension found in dataset. Available dimensions: {list(ds.dims.keys())}")
                    
                    logger.info(f"Using time dimension: {time_dim}")
                    
                    time_slice = ds.sel({time_dim: slice(start_date, end_date)})
                    if self.debug_mode:
                        logger.debug(f"Time slice data: {time_slice[time_dim].values}")
                    
                    for var_name in ds.data_vars:
                        if var_name in ['t2m', 'u10', 'v10', 'tp', 'q']:
                            var_data = time_slice[var_name].mean(dim=['latitude', 'longitude'])
                            if self.debug_mode:
                                logger.debug(f"Processed {var_name} values: {var_data.values}")
                            
                            hourly_data = {}
                            time_values = getattr(var_data, time_dim).values
                            for i, time_val in enumerate(time_values):
                                dt = pd.to_datetime(time_val)
                                date_str = dt.strftime('%Y-%m-%d')
                                if date_str not in result_data:
                                    result_data[date_str] = {}
                                result_data[date_str][var_name] = float(var_data.values[i]) if not np.isnan(var_data.values[i]) else None
                            
                            if all(v is None or v == 0.0 for d in result_data.values() for v in d.values()):
                                logger.warning(f"Invalid data for {var_name}: all values zero/null")
                    
                    ds.close()
                    
                    if actual_nc_file != filename and 'temp' in actual_nc_file:
                        import shutil
                        shutil.rmtree(os.path.dirname(actual_nc_file))
                        logger.info("Cleaned up extracted temporary files")
                    
                    return result_data
                    
                except Exception as e:
                    logger.error(f"Error processing NetCDF file {filename}: {e}")
                    raise        
    
    def _simulate_coordinate_data(self, latitude, longitude, start_date, end_date, variables=None):
        """Generate simulated ERA5 data for specific coordinates"""
        if variables is None:
            variables = self.surface_variables + self.pressure_variables
        
        result_data = {}
        total_days = (end_date - start_date).days + 1
        
        for date in pd.date_range(start_date, end_date):
            date_str = date.strftime('%Y-%m-%d')
            result_data[date_str] = {}
            for var in variables:
                if var == '2m_temperature':
                    day_of_year = date.timetuple().tm_yday
                    seasonal_temp = 15 + 10 * np.sin(2 * np.pi * day_of_year / 365)
                    noise = np.random.normal(0, 2)
                    result_data[date_str][var] = seasonal_temp + noise
                elif var == 'total_precipitation':
                    result_data[date_str][var] = max(0, np.random.exponential(0.5) if np.random.random() < 0.1 else 0)
                elif var in ['10m_u_component_of_wind', '10m_v_component_of_wind']:
                    result_data[date_str][var] = np.random.normal(0, 3)
                elif var == 'specific_humidity':
                    day_of_year = date.timetuple().tm_yday
                    seasonal_humidity = 0.008 + 0.004 * np.sin(2 * np.pi * day_of_year / 365)
                    result_data[date_str][var] = max(0.001, seasonal_humidity + np.random.normal(0, 0.001))
        
        logger.info(f"Generated simulated ERA5 data for coordinates ({latitude}, {longitude})")
        return result_data
    
    def download_era5_data(self, station, start_date, end_date):
        import sys
        logger.info(f"[DEBUG] download_era5_data called with station={station.name}, start_date={start_date}, end_date={end_date}")
        logger.info(f"[DEBUG] simulate_mode={self.simulate_mode}, sys.executable={sys.executable}")
        logger.info(f"[DEBUG] MEDIA_ROOT={getattr(settings, 'MEDIA_ROOT', None)}")
        logger.info(f"[DEBUG] ENVIRONMENT: {os.environ}")
        base_dir = os.path.join(settings.MEDIA_ROOT, 'era5_data', station.station_id)
        logger.info(f"[DEBUG] ERA5 base_dir: {os.path.abspath(base_dir)}")
        # Explicitly check for CDS API key
        if not self.api_key:
            logger.error("[ERROR] No CDS API key found. ERA5 download cannot proceed.")
            raise Exception("No CDS API key found. Please set CDSAPI_KEY in your environment or .cdsapirc file.")
        import sys
        logger.info(f"[DEBUG] download_era5_data called with station={station.name}, start_date={start_date}, end_date={end_date}")
        logger.info(f"[DEBUG] simulate_mode={self.simulate_mode}, sys.executable={sys.executable}")
        logger.info(f"[DEBUG] MEDIA_ROOT={getattr(settings, 'MEDIA_ROOT', None)}")
        logger.info(f"[DEBUG] ENVIRONMENT: {os.environ}")
        base_dir = os.path.join(settings.MEDIA_ROOT, 'era5_data', station.station_id)
        logger.info(f"[DEBUG] ERA5 base_dir: {os.path.abspath(base_dir)}")
        import sys
        logger.info(f"[DEBUG] download_era5_data called with station={station.name}, start_date={start_date}, end_date={end_date}")
        logger.info(f"[DEBUG] simulate_mode={self.simulate_mode}, sys.executable={sys.executable}")
        logger.info(f"[DEBUG] MEDIA_ROOT={getattr(settings, 'MEDIA_ROOT', None)}")
        logger.info(f"[DEBUG] ENVIRONMENT: {os.environ}")
        """
        Download ERA5 data for a station and date range
        """
        if self.simulate_mode:
            return self._simulate_era5_data(station, start_date, end_date)
        
        try:
            if not self.api_key:
                raise Exception("No CDS API key found.")
            
            base_dir = os.path.join(settings.MEDIA_ROOT, 'era5_data', station.station_id)
            surface_dir = os.path.join(base_dir, 'surface')
            pressure_dir = os.path.join(base_dir, 'pressure')
            
            os.makedirs(surface_dir, exist_ok=True)
            os.makedirs(pressure_dir, exist_ok=True)
            
            surface_success = self._download_surface_data(station, start_date, end_date, surface_dir)
            pressure_success = self._download_pressure_data(station, start_date, end_date, pressure_dir)
            
            if surface_success and pressure_success:
                return self._process_and_merge_data(station, start_date, end_date, surface_dir, pressure_dir)
            else:
                logger.error(f"Failed to download ERA5 data for {station.name}")
                return False
                
        except Exception as e:
            logger.error(f"Error downloading ERA5 data: {e}")
            return False
    
    def _download_surface_data_for_area(self, area, start_date, end_date, variables):
        """Download surface data for a specific area"""
        try:
            variable_mapping = {
                '2m_temperature': '2m_temperature',
                'total_precipitation': 'total_precipitation', 
                '10m_u_component_of_wind': '10m_u_component_of_wind',
                '10m_v_component_of_wind': '10m_v_component_of_wind'
            }
            
            era5_variables = [variable_mapping[var] for var in variables if var in variable_mapping]
            if not era5_variables:
                logger.warning(f"No valid surface variables found in {variables}")
                return {}
            
            date_list = pd.date_range(start=start_date, end=end_date, freq='D').strftime('%Y-%m-%d').tolist()
            request = {
                "variable": era5_variables,
                "year": sorted(list(set([d.split('-')[0] for d in date_list]))),
                "month": sorted(list(set([d.split('-')[1] for d in date_list]))),
                "day": sorted(list(set([d.split('-')[2] for d in date_list]))),
                "time": [f"{h:02d}:00" for h in range(24)],
                "data_format": "netcdf",
                "area": area,
            }
            
            import tempfile
            with tempfile.NamedTemporaryFile(suffix='.nc', delete=False) as tmp_file:
                tmp_filename = tmp_file.name
            
            retry_count = 0
            while retry_count < self.max_retries:
                try:
                    self.cds_client.retrieve("reanalysis-era5-land", request, tmp_filename)
                    break
                except Exception as e:
                    retry_count += 1
                    if retry_count >= self.max_retries:
                        raise e
                    logger.warning(f"Surface download attempt {retry_count} failed, retrying in {self.retry_delay}s...")
                    import time
                    time.sleep(self.retry_delay)
            
            result_data = self._process_netcdf_file_simple(tmp_filename, start_date, end_date)
            os.unlink(tmp_filename)
            return result_data
            
        except Exception as e:
            logger.error(f"Error downloading surface data for area {area}: {e}")
            raise
    
    def _download_pressure_data_for_area(self, area, start_date, end_date, variables):
        """Download pressure level data for a specific area"""
        try:
            variable_mapping = {
                'specific_humidity': 'specific_humidity'
            }
            
            era5_variables = [variable_mapping[var] for var in variables if var in variable_mapping]
            if not era5_variables:
                logger.warning(f"No valid pressure variables found in {variables}")
                return {}
            
            date_list = pd.date_range(start=start_date, end=end_date, freq='D').strftime('%Y-%m-%d').tolist()
            request = {
                "product_type": "reanalysis",
                "variable": era5_variables,
                "pressure_level": ["925"],
                "year": sorted(list(set([d.split('-')[0] for d in date_list]))),
                "month": sorted(list(set([d.split('-')[1] for d in date_list]))),
                "day": sorted(list(set([d.split('-')[2] for d in date_list]))),
                "time": [f"{h:02d}:00" for h in range(24)],
                "data_format": "netcdf",
                "area": area,
            }
            
            import tempfile
            with tempfile.NamedTemporaryFile(suffix='.nc', delete=False) as tmp_file:
                tmp_filename = tmp_file.name
            
            retry_count = 0
            while retry_count < self.max_retries:
                try:
                    self.cds_client.retrieve("reanalysis-era5-pressure-levels", request, tmp_filename)
                    break
                except Exception as e:
                    retry_count += 1
                    if retry_count >= self.max_retries:
                        raise e
                    logger.warning(f"Pressure download attempt {retry_count} failed, retrying in {self.retry_delay}s...")
                    import time
                    time.sleep(self.retry_delay)
            
            result_data = self._process_netcdf_file_simple(tmp_filename, start_date, end_date)
            os.unlink(tmp_filename)
            return result_data
            
        except Exception as e:
            logger.error(f"Error downloading pressure data for area {area}: {e}")
            raise

    def _download_surface_data(self, station, start_date, end_date, output_dir):
        """Download surface data using monthly batches"""
        try:
            logger.info(f"[DEBUG] Downloading surface data to directory: {os.path.abspath(output_dir)}")
            lat, lon = station.location.y, station.location.x
            area = [lat + 0.25, lon - 0.25, lat - 0.25, lon + 0.25]
            progress = tqdm(pd.date_range(start_date, end_date, freq='D'), desc="Downloading surface data") if tqdm else pd.date_range(start_date, end_date, freq='D')
            for day in progress:
                year = str(day.year)
                month = f"{day.month:02d}"
                day_str = f"{day.day:02d}"
                logger.info(f"Requesting surface data for {year}-{month}-{day_str}")
                request = {
                    "variable": [
                        "2m_temperature",
                        "10m_u_component_of_wind",
                        "10m_v_component_of_wind",
                        "total_precipitation"
                    ],
                    "year": year,
                    "month": month,
                    "day": [day_str],
                    "time": [f"{h:02d}:00" for h in range(24)],
                    "data_format": "netcdf",
                    "area": area,
                }
                filename = os.path.join(output_dir, f"era5_land_{year}_{month}_{day_str}.nc")
                logger.info(f"[DEBUG] Surface data file path: {os.path.abspath(filename)}")
                if os.path.exists(filename):
                    logger.info(f"Surface data already exists: {filename}")
                else:
                    self.cds_client.retrieve("reanalysis-era5-land", request, filename)
                    logger.info(f"Downloaded surface data: {filename}")
            return True
            
        except Exception as e:
            logger.error(f"Error downloading surface data: {e}")
            return False
    
    def _download_pressure_data(self, station, start_date, end_date, output_dir):
        """Download pressure data using monthly batches"""
        try:
            lat, lon = station.location.y, station.location.x
            area = [lat + 0.25, lon - 0.25, lat - 0.25, lon + 0.25]
            
            progress = tqdm(pd.date_range(start_date, end_date, freq='D'), desc="Downloading pressure data") if tqdm else pd.date_range(start_date, end_date, freq='D')
            for day in progress:
                year = str(day.year)
                month = f"{day.month:02d}"
                day_str = f"{day.day:02d}"
                logger.info(f"Requesting specific humidity for {year}-{month}-{day_str} at 925 hPa")
                request = {
                    "product_type": "reanalysis",
                    "variable": ["specific_humidity"],
                    "pressure_level": ["925"],
                    "year": year,
                    "month": month,
                    "day": [day_str],
                    "time": [f"{h:02d}:00" for h in range(24)],
                    "data_format": "netcdf",
                    "area": area
                }
                filename = os.path.join(output_dir, f"era5_q925_{year}_{month}_{day_str}.nc")
                if os.path.exists(filename):
                    logger.info(f"Pressure data already exists: {filename}")
                else:
                    self.cds_client.retrieve("reanalysis-era5-pressure-levels", request, filename)
                    logger.info(f"Downloaded pressure data: {filename}")
            return True
            
        except Exception as e:
            logger.error(f"Error downloading pressure data: {e}")
            return False
    
    def _process_and_merge_data(self, station, start_date, end_date, surface_dir, pressure_dir):
        """Process downloaded NetCDF files and merge into database records"""
        try:
            surface_data = self._process_surface_files(surface_dir, start_date, end_date)
            pressure_data = self._process_pressure_files(pressure_dir, start_date, end_date)
            return self._merge_and_save_data(station, surface_data, pressure_data)
            
        except Exception as e:
            logger.error(f"Error processing and merging data: {e}")
            return False
    
    def _process_surface_files(self, surface_dir, start_date, end_date):
        logger.info(f"[DEBUG] Processing surface files in directory: {os.path.abspath(surface_dir)}")
        """Process surface NetCDF files into daily averages, with file validation, ZIP handling, and improved error logging."""
        import struct
        import zipfile
        import tempfile
        surface_data = {}
        for filename in os.listdir(surface_dir):
            if filename.endswith('.nc') and filename.startswith('era5_land_'):
                filepath = os.path.join(surface_dir, filename)
                logger.info(f"[DEBUG] Processing file: {os.path.abspath(filepath)}")
                temp_nc_path = None
                try:
                    # File validation: check file size and magic number
                    file_size = os.path.getsize(filepath)
                    if file_size < 100:
                        logger.error(f"File {filename} is too small to be a valid NetCDF file (size: {file_size} bytes)")
                        with open(filepath, 'rb') as f:
                            head = f.read(64)
                        logger.error(f"First 64 bytes of {filename}: {head}")
                        continue
                    with open(filepath, 'rb') as f:
                        magic = f.read(3)
                    # If ZIP file (magic PK\x03), extract data_0.nc
                    if magic == b'PK\x03':
                        logger.info(f"File {filename} is a ZIP archive, extracting data_0.nc...")
                        with zipfile.ZipFile(filepath, 'r') as zip_ref:
                            nc_files = [f for f in zip_ref.namelist() if f.endswith('.nc')]
                            if not nc_files:
                                logger.error(f"No NetCDF file found in zip: {filename}")
                                continue
                            with zip_ref.open(nc_files[0]) as nc_file:
                                with tempfile.NamedTemporaryFile(suffix='.nc', delete=False) as tmp_nc:
                                    tmp_nc.write(nc_file.read())
                                    temp_nc_path = tmp_nc.name
                        logger.info(f"[DEBUG] Extracted NetCDF file to: {os.path.abspath(temp_nc_path)}")
                        nc_path = temp_nc_path
                    elif magic in [b'CDF', b'NC\x03', b'NC\x02']:
                        nc_path = filepath
                    else:
                        logger.error(f"File {filename} does not have a valid NetCDF magic number: {magic}")
                        with open(filepath, 'rb') as f:
                            head = f.read(64)
                        logger.error(f"First 64 bytes of {filename}: {head}")
                        continue
                    # Try opening with xarray
                    logger.info(f"[DEBUG] Opening NetCDF file: {nc_path}")
                    ds = xr.open_dataset(nc_path, engine='netcdf4')
                    daily_ds = xr.Dataset()
                    for var in ['t2m', 'u10', 'v10']:
                        if var in ds.data_vars:
                            daily_ds[var] = ds[var].resample(valid_time='1D').mean()
                    if 'tp' in ds.data_vars:
                        daily_ds['tp'] = ds['tp'].resample(valid_time='1D').sum()
                    df = daily_ds.to_dataframe().reset_index()
                    logger.info(f"[DEBUG] Raw dataframe from {nc_path} (head):\n{df.head()}\nColumns: {df.columns}")
                    for _, row in df.iterrows():
                        date_key = row['valid_time'].date()
                        if start_date <= date_key <= end_date:
                            if date_key not in surface_data:
                                surface_data[date_key] = {}
                            surface_data[date_key].update({
                                't2m': row.get('t2m', np.nan),
                                'u10': row.get('u10', np.nan),
                                'v10': row.get('v10', np.nan),
                                'tp': row.get('tp', np.nan)
                            })
                    ds.close()
                    # Clean up temp file if used
                    if temp_nc_path and os.path.exists(temp_nc_path):
                        os.unlink(temp_nc_path)
                except Exception as e:
                    logger.error(f"Error processing surface file {filename}: {e}")
                    # Log first 64 bytes for debugging
                    try:
                        with open(filepath, 'rb') as f:
                            head = f.read(64)
                        logger.error(f"First 64 bytes of {filename} (on error): {head}")
                    except Exception as e2:
                        logger.error(f"Could not read file {filename} for error context: {e2}")
                finally:
                    if temp_nc_path and os.path.exists(temp_nc_path):
                        try:
                            os.unlink(temp_nc_path)
                        except Exception:
                            pass
        return surface_data
    
    def _process_pressure_files(self, pressure_dir, start_date, end_date):
        """Process pressure NetCDF files into daily averages"""
        pressure_data = {}
        for filename in os.listdir(pressure_dir):
            if filename.endswith('.nc') and filename.startswith('era5_q925_'):
                filepath = os.path.join(pressure_dir, filename)
                try:
                    ds = xr.open_dataset(filepath)
                    daily_ds = ds['q'].resample(valid_time='1D').mean()
                    df = daily_ds.to_dataframe().reset_index()
                    for _, row in df.iterrows():
                        date_key = row['valid_time'].date()
                        if start_date <= date_key <= end_date:
                            pressure_data[date_key] = row.get('q', np.nan)
                    ds.close()
                except Exception as e:
                    logger.error(f"Error processing pressure file {filename}: {e}")
        return pressure_data
    
    def _merge_and_save_data(self, station, surface_data, pressure_data):
        """Merge surface and pressure data and save to database"""
        try:
            saved_count = 0
            all_dates = set(surface_data.keys()) | set(pressure_data.keys())
            
            for date_key in all_dates:
                surface_values = surface_data.get(date_key, {})
                t2m = surface_values.get('t2m')
                u10 = surface_values.get('u10')
                v10 = surface_values.get('v10')
                tp = surface_values.get('tp')
                q = pressure_data.get(date_key)
                logger.info(f"[save] {date_key}: t2m={t2m}, u10={u10}, v10={v10}, tp={tp}, q={q}")
                if all(v is None or np.isnan(v) for v in [t2m, u10, v10, tp, q]):
                    logger.warning(f"Skipping {date_key} for {station.name}: all values null/NaN")
                    continue
                era5_record, created = ERA5Data.objects.get_or_create(
                    station=station,
                    date=date_key,
                    defaults={
                        'temperature_2m': t2m if t2m is not None and not np.isnan(t2m) else None,
                        'u_component_10m': u10 if u10 is not None and not np.isnan(u10) else None,
                        'v_component_10m': v10 if v10 is not None and not np.isnan(v10) else None,
                        'total_precipitation': tp if tp is not None and not np.isnan(tp) else None,
                        'specific_humidity': q if q is not None and not np.isnan(q) else None,
                        'data_source': 'ERA5_CDS',
                        'download_timestamp': timezone.now(),
                        'processing_status': 'processed',
                        'is_complete': True
                    }
                )
                
                if not created:
                    era5_record.temperature_2m = t2m if t2m is not None and not np.isnan(t2m) else era5_record.temperature_2m
                    era5_record.u_component_10m = u10 if u10 is not None and not np.isnan(u10) else era5_record.u_component_10m
                    era5_record.v_component_10m = v10 if v10 is not None and not np.isnan(v10) else era5_record.v_component_10m
                    era5_record.total_precipitation = tp if tp is not None and not np.isnan(tp) else era5_record.total_precipitation
                    era5_record.specific_humidity = q if q is not None and not np.isnan(q) else era5_record.specific_humidity
                    era5_record.processing_status = 'processed'
                    era5_record.is_complete = True
                    era5_record.save()
                
                saved_count += 1
            
            logger.info(f"Successfully processed and saved {saved_count} ERA5 records for {station.name}")
            return True
            
        except Exception as e:
            logger.error(f"Error merging and saving data: {e}")
            return False
    
    def _simulate_era5_data(self, station, start_date, end_date):
        """Generate simulated ERA5 data for development/testing"""
        try:
            current_date = start_date
            while current_date <= end_date:
                era5_data, created = ERA5Data.objects.get_or_create(
                    station=station,
                    date=current_date,
                    defaults={
                        'temperature_2m': 15 + 10 * np.sin(2 * np.pi * current_date.timetuple().tm_yday / 365) + np.random.normal(0, 3),
                        'total_precipitation': max(0, np.random.exponential(2) + 5 * np.sin(2 * np.pi * (current_date.timetuple().tm_yday + 180) / 365)),
                        'u_component_10m': np.random.normal(0, 5),
                        'v_component_10m': np.random.normal(0, 5),
                        'specific_humidity': max(0.001, 0.01 + 0.005 * np.sin(2 * np.pi * current_date.timetuple().tm_yday / 365) + np.random.normal(0, 0.002)),
                        'data_source': 'ERA5_Simulated',
                        'download_timestamp': timezone.now(),
                        'is_complete': True,
                        'processing_status': 'validated'
                    }
                )
                current_date += timedelta(days=1)
                
            logger.info(f"Simulated ERA5 data generated for {station.name} from {start_date} to {end_date}")
            return True
            
        except Exception as e:
            logger.error(f"Error generating simulated ERA5 data: {e}")
            return False
    
    def preprocess_sequence_data(self, station, start_date, end_date):
        """Prepare ERA5 sequence data for model input (90-day sequences)"""
        try:
            era5_records = ERA5Data.objects.filter(
                station=station,
                date__range=[start_date, end_date],
                is_complete=True,
                processing_status__in=['processed', 'validated']
            ).order_by('date')
            
            if not era5_records.exists():
                raise ValueError(f"No ERA5 data available for station {station.name} between {start_date} and {end_date}")
            
            sequence_data = []
            for record in era5_records:
                daily_features = record.get_feature_vector()
                if daily_features is None or all(v == 0.0 for v in daily_features):
                    logger.warning(f"Invalid data for {record.date}: all values zero/null")
                    continue
                sequence_data.append(daily_features)
            
            expected_length = (end_date - start_date).days + 1
            if len(sequence_data) / expected_length < self.min_data_completeness:
                logger.error(f"Insufficient data: {len(sequence_data)}/{expected_length} days")
                raise ValueError("Data completeness below threshold")
            
            # Check for temporal gaps
            dates = [record.date for record in era5_records]
            gaps = [dates[i+1] - dates[i] for i in range(len(dates)-1)]
            max_gap = max((g.days for g in gaps), default=0)
            if max_gap > 3:
                logger.warning(f"Temporal gaps > 3 days detected: max {max_gap} days")
            
            # Validate lead time
            if (date.today() - end_date).days < 45:
                logger.warning(f"Sequence end date {end_date} too recent for 45-day lead time")
            
            sequence_array = np.array(sequence_data)
            if len(sequence_array) != expected_length:
                logger.warning(f"Sequence length mismatch: got {len(sequence_array)}, expected {expected_length}")
                sequence_array = self._interpolate_missing_data(sequence_array, expected_length)
            
            logger.info(f"Preprocessed sequence: {sequence_array.shape} for station {station.name}")
            return sequence_array
            
        except Exception as e:
            logger.error(f"Error preprocessing sequence data: {e}")
            raise
    
    def download_for_station(self, station, start_date, end_date, variables=None):
        """
        Download ERA5 data for a station over a date range
        """
        if not cdsapi:
            raise ImportError("cdsapi is required for ERA5 downloads")

        if not variables:
            variables = self.model_features

        if end_date > date.today() - timedelta(days=self.era5_delay_days):
            raise ValueError(f"Cannot download data beyond {date.today() - timedelta(days=self.era5_delay_days)} (ERA5 delay: {self.era5_delay_days} days)")

        if start_date > end_date:
            raise ValueError(f"Start date {start_date} is after end date {end_date}")

        area = station.era5_download_area
        logger.info(f"Downloading ERA5 data for {station.name} from {start_date} to {end_date}")

        data = {}
        current_date = start_date

        while current_date <= end_date:
            month_end = min(end_date, current_date + timedelta(days=30))  # Monthly chunks
            surface_file = self._download_single_day_surface(area, current_date, month_end, variables)
            pressure_file = None
            if not self.surface_only and any(v in variables for v in ['q', 'specific_humidity']):
                pressure_file = self._download_single_day_pressure(
                    station, current_date, month_end, variables=['specific_humidity']
                )
            daily_data = self._process_daily_era5_data(surface_file, pressure_file, current_date, month_end, station.latitude, station.longitude)
            data.update(daily_data)

            current_date = month_end + timedelta(days=1)

        return data
    
    def _interpolate_missing_data(self, sequence_array, expected_length):
        """Interpolate missing data points in sequence"""
        try:
            from scipy.interpolate import interp1d
            current_length = len(sequence_array)
            if current_length >= expected_length:
                return sequence_array[:expected_length]
            
            x_old = np.arange(current_length)
            x_new = np.linspace(0, current_length - 1, expected_length)
            interpolated_sequence = []
            for feature_idx in range(sequence_array.shape[1]):
                feature_values = sequence_array[:, feature_idx]
                interp_func = interp1d(x_old, feature_values, kind='linear', bounds_error=False, fill_value='extrapolate')
                interpolated_values = interp_func(x_new)
                interpolated_sequence.append(interpolated_values)
            
            result = np.array(interpolated_sequence).T
            logger.info(f"Interpolated sequence from {current_length} to {expected_length} days")
            return result
            
        except ImportError:
            logger.warning("SciPy not available, using simple interpolation")
            return self._simple_interpolate(sequence_array, expected_length)
        except Exception as e:
            logger.error(f"Error interpolating missing data: {e}")
            return self._pad_sequence(sequence_array, expected_length)
    
    def _simple_interpolate(self, sequence_array, expected_length):
        """Simple linear interpolation without scipy"""
        current_length = len(sequence_array)
        if current_length >= expected_length:
            return sequence_array[:expected_length]
        
        result = np.zeros((expected_length, sequence_array.shape[1]))
        for i in range(expected_length):
            old_index = (i * (current_length - 1)) / (expected_length - 1)
            low_idx = int(np.floor(old_index))
            high_idx = min(low_idx + 1, current_length - 1)
            weight = old_index - low_idx
            for feature_idx in range(sequence_array.shape[1]):
                low_val = sequence_array[low_idx, feature_idx]
                high_val = sequence_array[high_idx, feature_idx]
                result[i, feature_idx] = low_val + weight * (high_val - low_val)
        return result
    
    def _pad_sequence(self, sequence_array, expected_length):
        """Pad sequence with last values"""
        current_length = len(sequence_array)
        if current_length >= expected_length:
            return sequence_array[:expected_length]
        
        padding_needed = expected_length - current_length
        last_values = sequence_array[-1:].repeat(padding_needed, axis=0)
        result = np.vstack([sequence_array, last_values])
        return result
    
    def preprocess_for_model_inference(self, station, start_date, end_date, training_scaler_path=None):
        """Preprocess ERA5 data for model inference"""
        return self.preprocess_sequence_data(station, start_date, end_date)
    
    def download_daily_data(self, station, target_date, fill_gaps=False):
        """Download ERA5 data for a single day or fill gaps"""
        try:
            max_date = date.today() - timedelta(days=self.era5_delay_days)
            if target_date > max_date:
                logger.error(f"Target date {target_date} exceeds maximum allowed date {max_date}")
                return False
            
            logger.info(f"Cron-triggered daily download for {station.name} on {target_date}")
            if fill_gaps:
                status = self.get_download_status(station, target_date - timedelta(days=30), target_date)
                missing_dates = status['missing_dates']
                if missing_dates:
                    logger.info(f"Filling gaps for {station.name}: {missing_dates}")
                    self.download_and_save_era5_data(station, min(missing_dates), max(missing_dates))
            
            if self.simulate_mode:
                logger.info(f"Simulating daily ERA5 data for {station.name} on {target_date}")
                return self._generate_simulated_daily_data(station, target_date)
            
            area = station.era5_download_area
            logger.info(f"Downloading daily ERA5 data for {station.name} on {target_date}")
            
            surface_data = self._download_surface_daily(area, target_date)
            pressure_data = None
            if not self.surface_only:
                pressure_data = self._download_pressure_daily(area, target_date)
            
            daily_data = self._process_daily_data(surface_data, pressure_data, target_date)
            if daily_data:
                self._save_daily_data_to_database(station, target_date, daily_data)
                logger.info(f"Successfully processed daily data for {target_date}")
                
                status = self.get_download_status(station, target_date - timedelta(days=89), target_date)
                if status['complete_days'] < 50:
                    logger.warning(f"Insufficient complete days for {station.name}: {status['complete_days']}/90")
                    return False
                return True
            else:
                logger.error(f"Failed to process daily data for {target_date}")
                return False
                
        except Exception as e:
            logger.error(f"Error downloading daily data for {target_date}: {e}")
            return False
    
    def download_surface_data_only(self, station, target_date):
        """Download only surface data"""
        try:
            original_mode = self.surface_only
            self.surface_only = True
            result = self.download_daily_data(station, target_date)
            self.surface_only = original_mode
            return result
        except Exception as e:
            logger.error(f"Error downloading surface-only data: {e}")
            return False
    
    def download_and_save_era5_data(self, station, start_date, end_date, force=False, days_back=120):
        """Complete download and database save"""
        try:
            logger.info(f"Starting complete ERA5 download for {station.name} from {start_date} to {end_date}")
            if force:
                logger.info(f"Forcing data refresh for {station.name}")
                ERA5Data.objects.filter(station=station, date__range=[start_date, end_date]).delete()
            if days_back:
                start_date = end_date - timedelta(days=days_back - 1)
                logger.info(f"Adjusted start date to {start_date} for {days_back} days back")
            
            max_date = date.today() - timedelta(days=self.era5_delay_days)
            if end_date > max_date:
                logger.warning(f"Adjusting end_date to {max_date} due to ERA5 delay")
                end_date = max_date
            
            if self.simulate_mode:
                return self._simulate_era5_data(station, start_date, end_date)
            
            success_count = 0
            total_days = (end_date - start_date).days + 1
            data = self.download_for_station(station, start_date, end_date)
            
            for date in pd.date_range(start_date, end_date):
                date_str = date.strftime('%Y-%m-%d')
                daily_data = data.get(date_str, {})
                if daily_data.get('is_complete', False) and any(v is not None and v != 0.0 for v in daily_data.values() if v not in [True, False]):
                    ERA5Data.objects.create(
                        station=station,
                        date=date,
                        temperature_2m=daily_data.get('temperature_2m'),
                        total_precipitation=daily_data.get('total_precipitation'),
                        u_component_10m=daily_data.get('u_component_10m'),
                        v_component_10m=daily_data.get('v_component_10m'),
                        specific_humidity=daily_data.get('specific_humidity'),
                        data_source='ERA5_CDS',
                        download_timestamp=timezone.now(),
                        processing_status='processed',
                        is_complete=True
                    )
                    success_count += 1
                else:
                    logger.warning(f"Skipping database save for {date_str}: incomplete or all-zero data")
            
            success_rate = (success_count / total_days) * 100
            if success_rate < self.min_data_completeness * 100:
                logger.warning(f"Incomplete data: {success_count}/{total_days} days, below {self.min_data_completeness*100}% threshold")
                return False
            logger.info(f"Download complete: {success_count}/{total_days} days ({success_rate:.1f}% success)")
            return success_count > 0
            
        except Exception as e:
            logger.error(f"Error in complete download: {e}")
            return False
    
    def validate_configuration(self):
        """Validate downloader configuration and dependencies"""
        validation = {
            'api_key': self.api_key is not None or self.simulate_mode,
            'dependencies': all([xr, pd, np]),
            'configuration': hasattr(self, 'surface_variables') and hasattr(self, 'model_features'),
            'database': True,
            'errors': []
        }
        
        if not validation['api_key']:
            validation['errors'].append("No API key configured")
        if not validation['dependencies']:
            validation['errors'].append("Missing dependencies: xarray, pandas, or numpy")
        try:
            from .models import ERA5Data
        except Exception as e:
            validation['database'] = False
            validation['errors'].append(f"Database issue: {e}")
        
        return validation
    
    def get_download_status(self, station, start_date, end_date):
        """Get comprehensive download status for a station and date range"""
        try:
            total_days = (end_date - start_date).days + 1
            existing_data = ERA5Data.objects.filter(station=station, date__range=[start_date, end_date])
            complete_data = existing_data.filter(is_complete=True)
            incomplete_data = existing_data.filter(is_complete=False)
            existing_dates = set(existing_data.values_list('date', flat=True))
            all_dates = set(start_date + timedelta(days=i) for i in range(total_days))
            missing_dates = sorted(all_dates - existing_dates)
            
            status = {
                'total_days': total_days,
                'complete_days': complete_data.count(),
                'incomplete_days': incomplete_data.count(),
                'missing_days': len(missing_dates),
                'completion_rate': (complete_data.count() / total_days) * 100,
                'missing_dates': missing_dates[:10],
                'needs_download': len(missing_dates) > 0 or incomplete_data.count() > 0
            }
            return status
        except Exception as e:
            logger.error(f"Error getting download status: {e}")
            return None

def create_era5_downloader(mode='full', simulate=False, debug=False, simulate_mode=None, **kwargs):
    """Factory function to create ERA5Downloader with different configurations"""
    if simulate_mode is not None:
        simulate = simulate_mode
    config = {'simulate_mode': simulate, 'debug_mode': debug, **kwargs}
    
    if mode == 'surface':
        config['surface_only'] = True
        logger.info("Creating surface-only ERA5 downloader")
    elif mode == 'debug':
        config['debug_mode'] = True
        config['simulate_mode'] = True
        logger.info("Creating debug ERA5 downloader")
    elif mode == 'test':
        config['simulate_mode'] = True
        logger.info("Creating test ERA5 downloader")
    else:
        logger.info("Creating full-feature ERA5 downloader")
    
    return ERA5Downloader(**config)

CONSOLIDATION_INFO = {
    'version': '2.1.0',
    'consolidated_from': [
        'era5_utils_backup.py',
        'era5_simple_downloader.py',
        'era5_surface_test.py', 
        'complete_era5_downloader.py',
        'era5_downloader_clean.py'
    ],
    'features': [
        'Multiple download modes (full/surface-only/debug)',
        'Simulation mode for testing',
        'Comprehensive validation and status checking',
        'Backward compatibility with all previous implementations',
        'Factory function for easy configuration',
        'Enhanced error handling and logging',
        'Batched downloads for efficiency'
    ],
    'migration_date': '2025-08-24',
    'replaced_classes': [
        'SimpleERA5Downloader',
        'ERA5SurfaceOnlyDownloader', 
        'CompleteERA5Downloader',
        'CleanERA5Downloader'
    ]
}

logger.info(f"ERA5Downloader consolidated from {len(CONSOLIDATION_INFO['consolidated_from'])} implementations")

