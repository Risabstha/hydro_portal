from django.db import models
from django.contrib.gis.db import models as gis_models
from django.core.validators import MinValueValidator, MaxValueValidator
from datetime import datetime, timedelta, date
import uuid
import json

class DischargeStation(gis_models.Model):
    # Hydropower calculation parameters
    net_head = models.FloatField(
        help_text="Net head for energy calculation (meters)",
        null=True, blank=True, default=115.5
    )
    efficiency = models.FloatField(
        help_text="Turbine-generator efficiency (0-1)",
        null=True, blank=True, default=0.8827,
        validators=[MinValueValidator(0.0), MaxValueValidator(1.0)]
    )
    max_discharge_for_energy = models.FloatField(
        help_text="Max discharge (m³/s) for energy calculation cap",
        null=True, blank=True, default=29.75
    )
    """Model for water discharge monitoring stations - each with its own PyTorch model"""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=200, help_text="Station name (e.g., 'Hydropower X')")
    station_id = models.CharField(max_length=50, unique=True, help_text="Unique station identifier")
    location = gis_models.PointField(help_text="Station coordinates (primary point)")
    latitude = models.FloatField(
        help_text="Station latitude (decimal degrees, e.g., 27.7172)", 
        null=True, blank=True,
        validators=[MinValueValidator(-90.0), MaxValueValidator(90.0)]
    )
    longitude = models.FloatField(
        help_text="Station longitude (decimal degrees, e.g., 85.3240)", 
        null=True, blank=True,
        validators=[MinValueValidator(-180.0), MaxValueValidator(180.0)]
    )
    
    # ERA5 Download Area Configuration
    download_area_north = models.FloatField(
        help_text="North boundary for ERA5 download area (decimal degrees)", 
        null=True, blank=True,
        validators=[MinValueValidator(-90), MaxValueValidator(90)]
    )
    download_area_west = models.FloatField(
        help_text="West boundary for ERA5 download area (decimal degrees)", 
        null=True, blank=True,
        validators=[MinValueValidator(-180), MaxValueValidator(180)]
    )
    download_area_south = models.FloatField(
        help_text="South boundary for ERA5 download area (decimal degrees)", 
        null=True, blank=True,
        validators=[MinValueValidator(-90), MaxValueValidator(90)]
    )
    download_area_east = models.FloatField(
        help_text="East boundary for ERA5 download area (decimal degrees)", 
        null=True, blank=True,
        validators=[MinValueValidator(-180), MaxValueValidator(180)]
    )
    use_auto_area = models.BooleanField(
        default=True, 
        help_text="Use automatic area generation from location point (if False, uses custom area)"
    )
    
    elevation = models.FloatField(help_text="Station elevation in meters", null=True, blank=True)
    catchment_area = models.FloatField(help_text="Upstream catchment area in km²", null=True, blank=True)
    river_name = models.CharField(max_length=200, help_text="Name of the river", blank=True)
    country = models.CharField(max_length=100, blank=True)
    operator = models.CharField(max_length=200, help_text="Station operator/organization", blank=True)
    
    # Station-specific model configuration
    model_file_path = models.CharField(max_length=500, help_text="Path to station-specific PyTorch model file", blank=True)
    scaler_file_path = models.CharField(max_length=500, help_text="Path to station-specific scaler file", blank=True)
    denormalization_scaler_path = models.CharField(max_length=500, help_text="Path to station-specific denormalization scaler file", blank=True, null=True)
    model_description = models.TextField(help_text="Description of the station-specific model", blank=True)
    model_performance_score = models.FloatField(help_text="Model validation score (R², accuracy, etc.)", null=True, blank=True)
    
    # Station status and metadata
    is_active = models.BooleanField(default=True, help_text="Is station actively forecasting")
    is_model_ready = models.BooleanField(default=False, help_text="Is PyTorch model configured and ready")
    last_forecast_date = models.DateField(help_text="Last date forecasted", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Discharge Station"
        verbose_name_plural = "Discharge Stations"
        ordering = ['name']

    def __str__(self):
        return f"{self.name} ({self.station_id})"
    
    def save(self, *args, **kwargs):
        """Auto-sync latitude/longitude with location point field"""
        from django.contrib.gis.geos import Point
        
        # If latitude and longitude are provided, update the location point
        if self.latitude is not None and self.longitude is not None:
            self.location = Point(self.longitude, self.latitude)
        # If location point exists but lat/lon fields are empty, sync them
        elif self.location and (self.latitude is None or self.longitude is None):
            self.latitude = self.location.y
            self.longitude = self.location.x
            
        super().save(*args, **kwargs)
    
    @property
    def coordinates(self):
        """Get station coordinates as (longitude, latitude) for ERA5 downloads"""
        if self.location:
            return (self.location.x, self.location.y)
        return None
    
    @property
    def era5_download_area(self):
        """
        Get ERA5 download area as [North, West, South, East]
        Uses custom area if specified, otherwise auto-generates from location
        """
        if not self.use_auto_area and self.has_custom_area():
            # Use admin-specified custom area
            return [
                self.download_area_north,
                self.download_area_west, 
                self.download_area_south,
                self.download_area_east
            ]
        elif self.location:
            # Auto-generate area from location with default buffer
            lat, lon = self.location.y, self.location.x
            buffer = 0.5  # Default buffer in degrees
            return [
                lat + buffer,  # North
                lon - buffer,  # West
                lat - buffer,  # South
                lon + buffer   # East
            ]
        else:
            raise ValueError(f"Station {self.name} has no location or custom area configured")
    
    def has_custom_area(self):
        """Check if station has all custom area boundaries defined"""
        return all([
            self.download_area_north is not None,
            self.download_area_west is not None,
            self.download_area_south is not None,
            self.download_area_east is not None
        ])
    
    def set_custom_area(self, north, west, south, east):
        """Set custom download area and disable auto-area"""
        self.download_area_north = north
        self.download_area_west = west
        self.download_area_south = south
        self.download_area_east = east
        self.use_auto_area = False
        self.save()
    
    def get_area_info(self):
        """Get human-readable area information"""
        area = self.era5_download_area
        area_type = "Custom" if not self.use_auto_area and self.has_custom_area() else "Auto-generated"
        return {
            'type': area_type,
            'north': area[0],
            'west': area[1], 
            'south': area[2],
            'east': area[3],
            'size_degrees': {
                'lat_span': area[0] - area[2],  # North - South
                'lon_span': area[3] - area[1]   # East - West  
            }
        }
    def has_trained_model(self):
        """Check if station has a configured PyTorch model"""
        import os
        return (self.model_file_path and 
                os.path.exists(self.model_file_path) and
                self.is_model_ready)
    
    def get_latest_prediction(self):
        """Get the most recent prediction for this station"""
        return self.predictions.filter(processing_status='completed').first()
    
    def get_monthly_forecast(self, year, month):
        """Get monthly forecast for specific year/month"""
        return MonthlyForecast.objects.filter(
            station=self,
            target_year=year,
            target_month=month
        ).first()
    
    def get_era5_data_count(self):
        """Count available ERA5 data points for this station"""
        return self.era5_data.filter(is_complete=True).count()
    
    def get_validation_data_count(self):
        """Count available historical discharge records for validation"""
        return self.discharge_records.count()

class DischargeRecord(models.Model):
    """Model for storing historical discharge measurements"""
    station = models.ForeignKey(DischargeStation, on_delete=models.CASCADE, related_name='discharge_records')
    timestamp = models.DateTimeField(help_text="Measurement timestamp")
    discharge = models.FloatField(help_text="Discharge in m³/s", validators=[MinValueValidator(0)])
    water_level = models.FloatField(help_text="Water level in meters", null=True, blank=True)
    quality_flag = models.CharField(
        max_length=20,
        choices=[
            ('good', 'Good'),
            ('fair', 'Fair'),
            ('poor', 'Poor'),
            ('estimated', 'Estimated'),
            ('missing', 'Missing')
        ],
        default='good'
    )
    data_source = models.CharField(max_length=100, help_text="Source of the data", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Discharge Record"
        verbose_name_plural = "Discharge Records"
        ordering = ['-timestamp']
        unique_together = ['station', 'timestamp']

    def __str__(self):
        return f"{self.station.name} - {self.timestamp.strftime('%Y-%m-%d %H:%M')} - {self.discharge} m³/s"

class DischargePrediction(models.Model):
    """Model for storing discharge predictions"""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    station = models.ForeignKey(DischargeStation, on_delete=models.CASCADE, related_name='predictions')
    
    # Prediction details
    target_date = models.DateField(help_text="Date for which discharge is predicted")
    predicted_discharge = models.FloatField(help_text="Predicted discharge in m³/s", validators=[MinValueValidator(0)])
    predicted_energy = models.FloatField(help_text="Predicted daily energy in MWh", null=True, blank=True)
    
    # Confidence and uncertainty
    prediction_confidence = models.FloatField(
        help_text="Prediction confidence score (0-1)", 
        validators=[MinValueValidator(0), MaxValueValidator(1)],
        null=True, blank=True
    )
    confidence_lower = models.FloatField(help_text="Lower confidence bound in m³/s", null=True, blank=True)
    confidence_upper = models.FloatField(help_text="Upper confidence bound in m³/s", null=True, blank=True)
    
    # Model information
    model_name = models.CharField(max_length=100, help_text="Name of prediction model used")
    sequence_length = models.IntegerField(help_text="Input sequence length in days", default=90)
    forecast_type = models.CharField(
        max_length=20,
        choices=[
            ('daily', 'Daily'),
            ('monthly', 'Monthly'),
            ('seasonal', 'Seasonal')
        ],
        default='daily'
    )
    
    # Processing status
    processing_status = models.CharField(
        max_length=20,
        choices=[
            ('pending', 'Pending'),
            ('processing', 'Processing'),
            ('completed', 'Completed'),
            ('failed', 'Failed')
        ],
        default='pending'
    )
    
    # Validation (populated when actual discharge becomes available)
    actual_discharge = models.FloatField(help_text="Actual observed discharge in m³/s", null=True, blank=True)
    accuracy_score = models.FloatField(
        help_text="Prediction accuracy score (0-1)", 
        validators=[MinValueValidator(0), MaxValueValidator(1)],
        null=True, blank=True
    )
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Discharge Prediction"
        verbose_name_plural = "Discharge Predictions"
        ordering = ['-created_at']
        unique_together = ['station', 'target_date', 'model_name']

    def __str__(self):
        return f"{self.station.name} - {self.target_date} - {self.predicted_discharge:.2f} m³/s"

    @property
    def forecast_accuracy(self):
        """Calculate forecast accuracy if actual discharge is available"""
        if self.actual_discharge is not None and self.actual_discharge > 0:
            error = abs(self.predicted_discharge - self.actual_discharge)
            relative_error = error / self.actual_discharge
            accuracy = max(0, 1 - relative_error)
            return round(accuracy, 3)
        return None
        
    def calculate_accuracy(self):
        """Calculate and store accuracy score when actual data is available"""
        accuracy = self.forecast_accuracy
        if accuracy is not None:
            self.accuracy_score = accuracy
            self.save()
        return accuracy

class PredictionModel(models.Model):
    """Model for storing information about prediction models"""
    name = models.CharField(max_length=100, unique=True)
    version = models.CharField(max_length=50)
    description = models.TextField(blank=True)
    model_type = models.CharField(
        max_length=50,
        choices=[
            ('statistical', 'Statistical'),
            ('machine_learning', 'Machine Learning'),
            ('deep_learning', 'Deep Learning'),
            ('physical', 'Physical-based'),
            ('hybrid', 'Hybrid')
        ]
    )
    input_features = models.JSONField(help_text="List of input features used by the model")
    parameters = models.JSONField(help_text="Model parameters and configuration", blank=True, null=True)
    training_period = models.CharField(max_length=100, help_text="Training data period", blank=True)
    validation_score = models.FloatField(help_text="Model validation score", null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Prediction Model"
        verbose_name_plural = "Prediction Models"
        ordering = ['name']

    def __str__(self):
        return f"{self.name} v{self.version}"


class ERA5Data(models.Model):
    """Model for storing ERA5 reanalysis weather data"""
    station = models.ForeignKey(DischargeStation, on_delete=models.CASCADE, related_name='era5_data')
    date = models.DateField(help_text="Date of ERA5 data")
    
    # Primary ERA5 variables for discharge prediction (5 features)
    temperature_2m = models.FloatField(help_text="2m temperature in °C", null=True, blank=True)
    total_precipitation = models.FloatField(help_text="Total precipitation in mm", null=True, blank=True)
    u_component_10m = models.FloatField(help_text="10m U-component wind (East-West) in m/s", null=True, blank=True)
    v_component_10m = models.FloatField(help_text="10m V-component wind (North-South) in m/s", null=True, blank=True)
    specific_humidity = models.FloatField(help_text="Specific humidity in kg/kg", null=True, blank=True)
    
    # Data quality and processing
    data_source = models.CharField(max_length=50, default='ERA5')
    download_timestamp = models.DateTimeField(help_text="When data was downloaded")
    processing_status = models.CharField(
        max_length=20,
        choices=[
            ('raw', 'Raw Downloaded'),
            ('processed', 'Processed'),
            ('validated', 'Validated'),
            ('error', 'Error')
        ],
        default='raw'
    )
    is_complete = models.BooleanField(default=False, help_text="All required variables available")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "ERA5 Data"
        verbose_name_plural = "ERA5 Data"
        ordering = ['-date']
        unique_together = ['station', 'date']

    def __str__(self):
        return f"{self.station.name} - {self.date.strftime('%Y-%m-%d')} - ERA5"

    @property
    def is_available_for_prediction(self):
        """Check if data is ready for use in prediction (7-day delay rule)"""
        delay_threshold = datetime.now().date() - timedelta(days=7)
        return self.date <= delay_threshold and self.is_complete
    
    def get_feature_vector(self):
        """Get the 5-feature vector for model input in exact training order"""
        # Feature order MUST match your SurfaceInferencePreprocessor training order: ["t2m", "u10", "v10", "tp", "q"]
        return [
            self.temperature_2m or 0.0,        # t2m
            self.u_component_10m or 0.0,       # u10  
            self.v_component_10m or 0.0,       # v10
            self.total_precipitation or 0.0,   # tp
            self.specific_humidity or 0.0      # q
        ]
    
    @classmethod
    def get_feature_names(cls):
        """Get the names of the 5 input features in exact training order"""
        # Feature order MUST match your SurfaceInferencePreprocessor: ["t2m", "u10", "v10", "tp", "q"]
        return [
            'temperature_2m',      # t2m
            'u_component_10m',     # u10
            'v_component_10m',     # v10
            'total_precipitation', # tp
            'specific_humidity'    # q
        ]


class ForecastSequence(models.Model):
    """Model for managing input sequences for predictions"""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    station = models.ForeignKey(DischargeStation, on_delete=models.CASCADE, related_name='forecast_sequences')
    target_date = models.DateField(help_text="Date for which discharge is predicted")
    sequence_start_date = models.DateField(help_text="First date in 90-day input sequence")
    sequence_end_date = models.DateField(help_text="Last date in 90-day input sequence")
    
    # Sequence configuration with correct lead time logic
    sequence_length = models.IntegerField(default=90, help_text="Length of input sequence (90 days)")
    lead_time_days = models.IntegerField(default=45, help_text="Lead time from last input to prediction (45 days)")
    era5_delay_days = models.IntegerField(default=7, help_text="ERA5 data delay in days (informational)")
    
    # Input data validation
    data_completeness = models.FloatField(
        help_text="Percentage of complete data in sequence",
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        null=True, blank=True
    )
    is_ready_for_prediction = models.BooleanField(default=False)
    
    # Rolling window metadata
    window_position = models.IntegerField(default=1, help_text="Position in monthly sequence (1-31)")
    is_rolling_window = models.BooleanField(default=True, help_text="Is this part of a rolling window sequence")
    
    # Processing metadata
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    last_processed = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Forecast Sequence"
        verbose_name_plural = "Forecast Sequences"
        ordering = ['-target_date']
        unique_together = ['station', 'target_date']

    def __str__(self):
        return f"{self.station.name} - Target: {self.target_date} - Sequence: {self.sequence_start_date} to {self.sequence_end_date}"

    def calculate_sequence_dates(self):
        """Calculate sequence start and end dates for 90-day input sequence with 45-day lead time"""
        # Correct logic:
        # Prediction Date = Last Input Date + 45 days (lead time)
        # Last Input Date = Prediction Date - 45 days  
        # First Input Date = Last Input Date - 89 days (90 days total, inclusive)
        
        # Example: target_date = 2025-03-01, lead_days = 45, input_days = 90
        # last_input_date = 2025-03-01 - 45 days = 2025-01-15
        # first_input_date = 2025-01-15 - 89 days = 2024-10-18
        
        lead_days = 45  # Fixed 45-day lead time
        input_days = 90  # Fixed 90-day input sequence
        
        # Calculate last input date (45 days before prediction)
        self.sequence_end_date = self.target_date - timedelta(days=lead_days)
        
        # Calculate first input date (89 days before last input date for 90-day sequence)
        self.sequence_start_date = self.sequence_end_date - timedelta(days=input_days - 1)
        
    def validate_data_availability(self):
        """Check if all required ERA5 data is available for the 90-day sequence"""
        from django.db.models import Count
        
        total_days = self.sequence_length  # 90 days
        available_data = ERA5Data.objects.filter(
            station=self.station,
            date__range=[self.sequence_start_date, self.sequence_end_date],
            is_complete=True,
            processing_status__in=['validated', 'processed']  # Accept both validated and processed data
        ).count()
        
        self.data_completeness = (available_data / total_days) * 100
        # Require at least 50 days of data (not percentage, but absolute count)
        self.is_ready_for_prediction = available_data >= 50  # Minimum 50 days of actual data
        
        return self.is_ready_for_prediction
        
    def get_rolling_window_sequence(self):
        """Get the next sequence in rolling window (shift by 1 day)"""
        next_target = self.target_date + timedelta(days=1)
        next_sequence = ForecastSequence(
            station=self.station,
            target_date=next_target,
            sequence_length=self.sequence_length,
            lead_time_days=self.lead_time_days,
            era5_delay_days=self.era5_delay_days,
            window_position=self.window_position + 1,
            is_rolling_window=True
        )
        next_sequence.calculate_sequence_dates()
        return next_sequence
        
    def save(self, *args, **kwargs):
        if not self.sequence_start_date or not self.sequence_end_date:
            self.calculate_sequence_dates()
        super().save(*args, **kwargs)


class MonthlyForecast(models.Model):
    """Monthly forecast aggregating daily predictions with rolling window approach"""
    station = models.ForeignKey(DischargeStation, on_delete=models.CASCADE)
    target_year = models.IntegerField()
    target_month = models.IntegerField()
    
    # Aggregated forecast statistics from all daily predictions in the month
    mean_discharge = models.FloatField(null=True, blank=True, help_text="Mean predicted discharge for month")
    min_discharge = models.FloatField(null=True, blank=True, help_text="Minimum predicted discharge")
    max_discharge = models.FloatField(null=True, blank=True, help_text="Maximum predicted discharge")
    std_discharge = models.FloatField(null=True, blank=True, help_text="Standard deviation of predictions")
    
    # Monthly energy statistics (calculated using average monthly discharge method)
    total_energy_mwh = models.FloatField(null=True, blank=True, help_text="Total monthly energy using average discharge method: avg_Q × 24hrs × days_in_month")
    mean_energy_mwh = models.FloatField(null=True, blank=True, help_text="Daily energy using average monthly discharge: η×ρ×g×Q_avg×H×24/10^6")
    min_energy_mwh = models.FloatField(null=True, blank=True, help_text="Minimum daily energy prediction in MWh/day")
    max_energy_mwh = models.FloatField(null=True, blank=True, help_text="Maximum daily energy prediction in MWh/day")
    std_energy_mwh = models.FloatField(null=True, blank=True, help_text="Standard deviation of daily energy predictions in MWh/day")
    
    # Rolling window metadata
    total_daily_forecasts = models.IntegerField(default=0, help_text="Number of daily predictions aggregated")
    rolling_window_days = models.IntegerField(default=90, help_text="Length of rolling sequence window")
    
    # Uncertainty quantification
    prediction_confidence = models.FloatField(null=True, blank=True, help_text="Average confidence across daily predictions")
    uncertainty_band_lower = models.FloatField(null=True, blank=True, help_text="Lower uncertainty bound")
    uncertainty_band_upper = models.FloatField(null=True, blank=True, help_text="Upper uncertainty bound")
    
    # Processing metadata
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    processing_status = models.CharField(
        max_length=20,
        choices=[
            ('pending', 'Pending'),
            ('processing', 'Processing'),
            ('completed', 'Completed'),
            ('failed', 'Failed')
        ],
        default='pending'
    )
    
    class Meta:
        unique_together = ['station', 'target_year', 'target_month']
        ordering = ['-target_year', '-target_month']
        
    def __str__(self):
        return f"{self.station.name} - {self.target_year}-{self.target_month:02d}"
        
    def get_month_date_range(self):
        """Get the first and last day of the target month"""
        from calendar import monthrange
        first_day = date(self.target_year, self.target_month, 1)
        last_day_num = monthrange(self.target_year, self.target_month)[1]
        last_day = date(self.target_year, self.target_month, last_day_num)
        return first_day, last_day
        
    def aggregate_daily_predictions(self):
        """
        Aggregate all daily predictions for this month using average monthly discharge approach.
        
        Energy Calculation Method:
        1. Calculate average monthly discharge from all daily predictions
        2. Apply discharge cap (max_discharge_for_energy)
        3. Calculate daily energy: Power = η × ρ × g × Q_avg × H / 10^6, Energy = Power × 24
        4. Calculate total monthly energy: Daily Energy × Days in Month
        
        Only calculates energy when complete month data is available (predictions == days_in_month)
        """
        from django.db.models import Avg, Min, Max, StdDev, Count, Sum
        from calendar import monthrange
        import numpy as np
        
        first_day, last_day = self.get_month_date_range()
        
        # Calculate expected number of days in this month
        days_in_month = monthrange(self.target_year, self.target_month)[1]
        
        # Get all daily predictions for this month
        daily_predictions = DischargePrediction.objects.filter(
            station=self.station,
            target_date__range=[first_day, last_day]
        ).aggregate(
            mean_discharge=Avg('predicted_discharge'),
            min_discharge=Min('predicted_discharge'),
            max_discharge=Max('predicted_discharge'),
            std_discharge=StdDev('predicted_discharge'),
            count=Count('id'),
            avg_confidence=Avg('prediction_confidence'),
            # Energy aggregations
            total_energy=Sum('predicted_energy'),
            mean_energy=Avg('predicted_energy'),
            min_energy=Min('predicted_energy'),
            max_energy=Max('predicted_energy'),
            std_energy=StdDev('predicted_energy')
        )
        
        # Update monthly forecast with aggregated discharge values
        self.mean_discharge = daily_predictions['mean_discharge']
        self.min_discharge = daily_predictions['min_discharge'] 
        self.max_discharge = daily_predictions['max_discharge']
        self.std_discharge = daily_predictions['std_discharge'] or 0
        self.total_daily_forecasts = daily_predictions['count'] or 0
        self.prediction_confidence = daily_predictions['avg_confidence']
        
        # Monthly Energy Calculation using Average Monthly Discharge (Your Preferred Approach)
        predictions_count = daily_predictions['count'] or 0
        
        if predictions_count == days_in_month:
            # Complete month data available - calculate monthly energy using average discharge approach
            
            # Get station hydropower parameters
            efficiency = self.station.efficiency or 0.8827  # η
            net_head = self.station.net_head or 115.5  # H (meters)
            max_discharge = self.station.max_discharge_for_energy or 29.75  # Max Q for energy calc
            
            # Use average monthly discharge for energy calculation
            average_monthly_discharge = daily_predictions['mean_discharge']
            
            if average_monthly_discharge is not None:
                # Apply discharge cap for energy calculation
                discharge_for_energy = min(average_monthly_discharge, max_discharge)
                
                # Calculate daily energy using average discharge
                # Power (MW) = η × ρ × g × Q × H / 10^6
                # Where: ρ = 1000 kg/m³, g = 9.81 m/s²
                daily_power_mw = (efficiency * 1000 * 9.81 * discharge_for_energy * net_head) / 1e6
                
                # Daily Energy (MWh) = Power × 24 hours
                daily_energy_from_avg_discharge = daily_power_mw * 24
                
                # Total Monthly Energy = Daily Energy × Days in Month
                total_monthly_energy = daily_energy_from_avg_discharge * days_in_month
                
                # Store energy values using average discharge method
                self.total_energy_mwh = total_monthly_energy
                self.mean_energy_mwh = daily_energy_from_avg_discharge
                
                # For min/max/std, use the individual daily energy values from database
                self.min_energy_mwh = daily_predictions['min_energy']
                self.max_energy_mwh = daily_predictions['max_energy']
                self.std_energy_mwh = daily_predictions['std_energy'] or 0
                
                print(f"✓ Complete month data: {predictions_count}/{days_in_month} days")
                print(f"  Average monthly discharge: {average_monthly_discharge:.2f} m³/s")
                print(f"  Discharge used for energy: {discharge_for_energy:.2f} m³/s")
                print(f"  Daily energy from avg discharge: {daily_energy_from_avg_discharge:.2f} MWh/day")
                print(f"  Total monthly energy: {total_monthly_energy:.2f} MWh")
                
            else:
                # Fallback: No discharge data available
                self.total_energy_mwh = None
                self.mean_energy_mwh = None
                self.min_energy_mwh = None
                self.max_energy_mwh = None
                self.std_energy_mwh = None
                print(f"✗ No discharge data available for energy calculation")
                
        else:
            # Incomplete month data - do not calculate monthly energy yet
            self.total_energy_mwh = None
            self.mean_energy_mwh = None
            self.min_energy_mwh = None
            self.max_energy_mwh = None
            self.std_energy_mwh = None
            
            print(f"✗ Incomplete month data: {predictions_count}/{days_in_month} days")
            print(f"  Monthly energy calculation postponed until complete data available")
        
        # Calculate uncertainty bands (assuming normal distribution)
        if self.mean_discharge and self.std_discharge:
            confidence_interval = 1.96 * self.std_discharge  # 95% confidence interval
            self.uncertainty_band_lower = max(0, self.mean_discharge - confidence_interval)
            self.uncertainty_band_upper = self.mean_discharge + confidence_interval
        
        self.processing_status = 'completed'
        self.save()
    
    def calculate_monthly_energy_from_average_discharge(self):
        """
        Alternative energy calculation using average monthly discharge
        Monthly Energy = η × ρ × g × Q_avg × H × 24 / 10^6
        where Q_avg is the average monthly discharge
        """
        from calendar import monthrange
        
        first_day, last_day = self.get_month_date_range()
        days_in_month = monthrange(self.target_year, self.target_month)[1]
        
        # Check if we have complete discharge data for the month
        predictions_count = DischargePrediction.objects.filter(
            station=self.station,
            target_date__range=[first_day, last_day]
        ).count()
        
        if predictions_count == days_in_month:
            # Complete month data available - calculate monthly energy from average discharge
            
            # Get station hydropower parameters
            efficiency = self.station.efficiency or 0.8827  # η
            net_head = self.station.net_head or 115.5  # H (meters)
            max_discharge = self.station.max_discharge_for_energy or 29.75  # Max Q for energy calc
            
            # Use the already calculated average discharge for the month
            if self.mean_discharge is not None:
                average_monthly_discharge = self.mean_discharge
                
                # Apply discharge cap for energy calculation
                discharge_for_energy = min(average_monthly_discharge, max_discharge)
                
                # Calculate monthly power using average discharge
                # Power (MW) = η × ρ × g × Q × H / 10^6
                # Where: ρ = 1000 kg/m³, g = 9.81 m/s²
                monthly_power_mw = (efficiency * 1000 * 9.81 * discharge_for_energy * net_head) / 1e6
                
                # Daily Energy (MWh) = Power × 24 hours  
                daily_energy_from_avg_discharge = monthly_power_mw * 24
                
                # Total Monthly Energy = Daily Energy × Days in Month
                total_monthly_energy_from_avg_discharge = daily_energy_from_avg_discharge * days_in_month
                
                return {
                    'method': 'average_discharge',
                    'average_monthly_discharge_m3s': average_monthly_discharge,
                    'discharge_used_for_energy': discharge_for_energy,
                    'monthly_power_mw': monthly_power_mw,
                    'daily_energy_mwh': daily_energy_from_avg_discharge,
                    'total_monthly_energy_mwh': total_monthly_energy_from_avg_discharge,
                    'days_in_month': days_in_month,
                    'station_parameters': {
                        'efficiency': efficiency,
                        'net_head_m': net_head,
                        'max_discharge_m3s': max_discharge
                    },
                    'data_completeness': 'complete',
                    'days_available': predictions_count,
                    'days_in_month': days_in_month
                }
            else:
                return {
                    'method': 'average_discharge',
                    'error': 'No average discharge calculated yet',
                    'data_completeness': 'incomplete'
                }
        else:
            return {
                'method': 'average_discharge',
                'error': f'Incomplete month data: {predictions_count}/{days_in_month} days',
                'data_completeness': 'incomplete',
                'days_available': predictions_count,
                'days_in_month': days_in_month
            }
    
    def compare_energy_calculation_methods(self):
        """
        Compare both energy calculation methods:
        1. Sum of daily energies approach (existing)
        2. Average monthly discharge approach (new)
        """
        # Method 1: Sum of daily energies (your original implementation)
        method1_total = self.total_energy_mwh
        method1_avg_daily = self.mean_energy_mwh
        
        # Method 2: Average monthly discharge approach
        method2_result = self.calculate_monthly_energy_from_average_discharge()
        
        comparison = {
            'station': self.station.name,
            'period': f"{self.target_year}-{self.target_month:02d}",
            
            'method1_daily_sum': {
                'approach': 'Sum of individual daily energies',
                'total_monthly_energy_mwh': method1_total,
                'average_daily_energy_mwh': method1_avg_daily,
                'data_available': method1_total is not None
            },
            
            'method2_avg_discharge': {
                'approach': 'Average monthly discharge × 24 hours × days',
                'total_monthly_energy_mwh': method2_result.get('total_monthly_energy_mwh'),
                'daily_energy_mwh': method2_result.get('daily_energy_mwh'),
                'average_discharge_used': method2_result.get('average_monthly_discharge_m3s'),
                'monthly_power_mw': method2_result.get('monthly_power_mw'),
                'data_available': method2_result.get('data_completeness') == 'complete'
            }
        }
        
        # Calculate difference if both methods have results
        if (method1_total is not None and 
            method2_result.get('total_monthly_energy_mwh') is not None):
            
            difference = abs(method1_total - method2_result['total_monthly_energy_mwh'])
            percentage_diff = (difference / method1_total) * 100
            
            comparison['comparison'] = {
                'both_methods_available': True,
                'difference_mwh': difference,
                'percentage_difference': percentage_diff,
                'similar_results': percentage_diff < 5  # Within 5%
            }
        else:
            comparison['comparison'] = {
                'both_methods_available': False,
                'reason': 'One or both methods lack complete data'
            }
            
        return comparison
    
    def get_monthly_energy_summary(self):
        """Get comprehensive monthly energy summary using average discharge method"""
        return {
            'station_name': self.station.name,
            'station_id': str(self.station.id),
            'year': self.target_year,
            'month': self.target_month,
            'month_name': date(self.target_year, self.target_month, 1).strftime('%B'),
            
            # Energy statistics (calculated using average monthly discharge)
            'calculation_method': 'average_monthly_discharge',
            'total_monthly_energy_mwh': self.total_energy_mwh or 0,
            'daily_energy_from_avg_discharge_mwh': self.mean_energy_mwh or 0,
            'min_daily_energy_mwh': self.min_energy_mwh or 0,
            'max_daily_energy_mwh': self.max_energy_mwh or 0,
            'energy_std_deviation': self.std_energy_mwh or 0,
            
            # Discharge statistics (source data for energy calculation)
            'average_monthly_discharge_m3s': self.mean_discharge or 0,
            'min_daily_discharge_m3s': self.min_discharge or 0,
            'max_daily_discharge_m3s': self.max_discharge or 0,
            'discharge_std_deviation': self.std_discharge or 0,
            
            # Station parameters used in calculation
            'hydropower_parameters': {
                'efficiency': self.station.efficiency,
                'net_head_m': self.station.net_head,
                'max_discharge_for_energy_m3s': self.station.max_discharge_for_energy
            },
            
            # Metadata
            'total_daily_forecasts': self.total_daily_forecasts,
            'prediction_confidence': self.prediction_confidence or 0,
            'processing_status': self.processing_status,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
        }
    
    def get_daily_predictions_with_energy(self):
        """Get all daily predictions for this month with energy data"""
        first_day, last_day = self.get_month_date_range()
        
        return DischargePrediction.objects.filter(
            station=self.station,
            target_date__range=[first_day, last_day]
        ).values(
            'target_date',
            'predicted_discharge',
            'predicted_energy',
            'prediction_confidence',
            'processing_status'
        ).order_by('target_date')

class PipelineRun(models.Model):
    """Model for tracking automated pipeline executions"""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    run_type = models.CharField(
        choices=[
            ('daily', 'Daily Update'),
            ('monthly', 'Monthly Forecast'),
            ('era5_download', 'ERA5 Download'),
            ('data_validation', 'Data Validation'),
            ('model_prediction', 'Model Prediction'),
            ('plot_generation', 'Plot Generation')
        ]
    )
    station = models.ForeignKey(DischargeStation, on_delete=models.CASCADE, related_name='pipeline_runs', null=True, blank=True)
    target_date = models.DateField(help_text="Target date for processing")
    
    # Execution status
    status = models.CharField(
        max_length=20,
        choices=[
            ('queued', 'Queued'),
            ('running', 'Running'),
            ('completed', 'Completed'),
            ('failed', 'Failed'),
            ('cancelled', 'Cancelled')
        ],
        default='queued'
    )
    
    # Timing
    scheduled_time = models.DateTimeField(help_text="When pipeline was scheduled to run")
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    duration_seconds = models.IntegerField(null=True, blank=True)
    
    # Results and logging
    processed_records = models.IntegerField(default=0)
    error_count = models.IntegerField(default=0)
    log_messages = models.JSONField(default=list, blank=True)
    output_files = models.JSONField(default=list, blank=True, help_text="Generated files (plots, data)")
    
    # Configuration
    parameters = models.JSONField(default=dict, blank=True, help_text="Run parameters")
    
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Pipeline Run"
        verbose_name_plural = "Pipeline Runs"
        ordering = ['-scheduled_time']

    def __str__(self):
        station_name = self.station.name if self.station else "All Stations"
        return f"{self.run_type} - {station_name} - {self.target_date} - {self.status}"

    def add_log(self, level, message):
        """Add log message to the run"""
        log_entry = {
            'timestamp': datetime.now().isoformat(),
            'level': level,
            'message': message
        }
        self.log_messages.append(log_entry)
        self.save()

    def mark_started(self):
        """Mark pipeline run as started"""
        self.status = 'running'
        self.started_at = datetime.now()
        self.save()

    def mark_completed(self):
        """Mark pipeline run as completed"""
        self.status = 'completed'
        self.completed_at = datetime.now()
        if self.started_at:
            duration = self.completed_at - self.started_at
            self.duration_seconds = int(duration.total_seconds())
        self.save()

    def mark_failed(self, error_message):
        """Mark pipeline run as failed"""
        self.status = 'failed'
        self.completed_at = datetime.now()
        if self.started_at:
            duration = self.completed_at - self.started_at
            self.duration_seconds = int(duration.total_seconds())
        self.add_log('ERROR', error_message)
        self.save()
