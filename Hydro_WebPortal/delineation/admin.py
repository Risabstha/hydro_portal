# from django.contrib import admin
# from .models import WatershedDelineation, ProcessingLog, UserSession

# admin.site.register(WatershedDelineation)
# admin.site.register(ProcessingLog)
# admin.site.register(UserSession)
# from django.contrib import admin

# Register your models here.

import json

from django.contrib import admin
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from .models import WatershedDelineation, ProcessingLog, UserSession


class ProcessingLogInline(admin.TabularInline):
    """Inline display of processing logs"""
    model = ProcessingLog
    extra = 0
    readonly_fields = ('step', 'message', 'level', 'timestamp', 'duration_ms')
    can_delete = False


@admin.register(WatershedDelineation)
class WatershedDelineationAdmin(admin.ModelAdmin):
    """Admin interface for watershed delineation records"""
    
    list_display = (
        'id_display',
        'click_latitude',
        'click_longitude',
        'watershed_area_km2',
        'success',
        'created_at'
    )
    
    list_filter = (
        'success',
        'created_at',
    )
    
    search_fields = (
        'id',
        'session_key',
    )
    
    readonly_fields = (
        'id',
        'session_key',
        'click_point',
        'click_latitude',
        'click_longitude',
        'clicked_point_map',
        'watershed_polygon_map',
        'watershed_area_km2',
        'main_stream_length_km',
        'stream_order',
        'drainage_density',
        'area_below_3000m_km2',
        'area_below_3000m_percent',
        'area_below_5000m_km2',
        'area_below_5000m_percent',
        'processing_time_seconds',
        'success',
        'error_message',
        'created_at',
        'updated_at',
    )
    
    fieldsets = (
        ('Identification', {
            'fields': ('id', 'session_key', 'created_at', 'updated_at')
        }),
        ('Input Parameters', {
            'fields': ('click_point', 'click_latitude', 'click_longitude', 'clicked_point_map')
        }),
        ('Results', {
            'fields': (
                'success',
                'watershed_polygon_map',
                'watershed_area_km2',
                'main_stream_length_km',
                'stream_order',
                'drainage_density',
                'processing_time_seconds',
            )
        }),
        ('Elevation Analysis', {
            'fields': (
                'area_below_3000m_km2',
                'area_below_3000m_percent',
                'area_below_5000m_km2',
                'area_below_5000m_percent',
            ),
            'classes': ('collapse',)
        }),
        ('Errors', {
            'fields': ('error_message',),
            'classes': ('collapse',)
        }),
    )
    
    inlines = [ProcessingLogInline]
    
    # Disable deletion
    def has_delete_permission(self, request, obj=None):
        return False
    
    # Disable addition
    def has_add_permission(self, request):
        return False

    def _render_map(self, map_id, point_feature, polygon_geojson=None, latitude=28.5, longitude=84.0):
        point_json = mark_safe(json.dumps(point_feature))
        polygon_json = mark_safe(json.dumps(polygon_geojson)) if polygon_geojson else mark_safe("null")

        return format_html(
            '''
            <link
                rel="stylesheet"
                href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"
                integrity="sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY="
                crossorigin=""
            >
            <style>
                #{0} {{
                    width: 30rem;
                    min-height: 360px;
                    border: 1px solid #ddd;
                }}

                @media (max-width: 768px) {{
                    #{0} {{
                        width: 22rem;
                        min-height: 300px;
                    }}
                }}
            </style>
            <div id="{0}"></div>
            <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
            <script>
                (function() {{
                    const mapElement = document.getElementById('{0}');
                    if (!mapElement || mapElement.dataset.initialized === '1') {{
                        return;
                    }}
                    mapElement.dataset.initialized = '1';

                    const pointFeature = {1};
                    const polygonGeometry = {2};

                    const map = L.map('{0}');
                    L.tileLayer('https://{{s}}.basemaps.cartocdn.com/light_all/{{z}}/{{x}}/{{y}}{{r}}.png', {{
                        attribution: '&copy; <a href="https://carto.com/attributions">CARTO</a>',
                        maxZoom: 19
                    }}).addTo(map);

                    const clickedPointLayer = L.geoJSON(pointFeature, {{
                        pointToLayer: function(feature, latlng) {{
                            return L.circleMarker(latlng, {{
                                radius: 7,
                                color: '#0b5ed7',
                                fillColor: '#0b5ed7',
                                fillOpacity: 0.85,
                                weight: 2
                            }}).bindPopup('Clicked Point');
                        }}
                    }}).addTo(map);

                    let bounds = clickedPointLayer.getBounds();

                    if (polygonGeometry) {{
                        const polygonFeature = {{
                            type: 'Feature',
                            geometry: polygonGeometry,
                            properties: {{ name: 'Watershed Polygon' }}
                        }};

                        const polygonLayer = L.geoJSON(polygonFeature, {{
                            style: {{
                                color: '#198754',
                                weight: 3,
                                fillColor: '#4ade80',
                                fillOpacity: 0.25
                            }}
                        }}).addTo(map);

                        if (polygonLayer.getBounds().isValid()) {{
                            bounds = polygonLayer.getBounds();
                            bounds.extend(clickedPointLayer.getBounds());
                        }}
                    }}

                    if (bounds.isValid()) {{
                        map.fitBounds(bounds, {{ padding: [20, 20] }});
                    }} else {{
                        map.setView([{3}, {4}], 11);
                    }}
                }})();
            </script>
            ''',
            map_id,
            point_json,
            polygon_json,
            latitude,
            longitude,
        )

    def clicked_point_map(self, obj):
        if not obj:
            return "Map preview is available after the watershed record is saved."

        map_id = f"clicked-point-map-{str(obj.id).replace('-', '')}"
        point_feature = {
            "type": "Feature",
            "geometry": {
                "type": "Point",
                "coordinates": [obj.click_longitude, obj.click_latitude],
            },
            "properties": {
                "name": "Clicked Point",
            },
        }

        return self._render_map(
            map_id=map_id,
            point_feature=point_feature,
            polygon_geojson=None,
            latitude=obj.click_latitude,
            longitude=obj.click_longitude,
        )

    clicked_point_map.short_description = 'Clicked Point Map'

    def watershed_polygon_map(self, obj):
        if not obj:
            return "Polygon preview is available after the watershed record is saved."

        if not obj.watershed_polygon:
            return "No watershed polygon available for this record yet."

        map_id = f"watershed-polygon-map-{str(obj.id).replace('-', '')}"
        point_feature = {
            "type": "Feature",
            "geometry": {
                "type": "Point",
                "coordinates": [obj.click_longitude, obj.click_latitude],
            },
            "properties": {
                "name": "Clicked Point",
            },
        }
        try:
            polygon_geojson = json.loads(obj.watershed_polygon.geojson)
        except Exception:
            return "Unable to render watershed polygon geometry for this record."

        return self._render_map(
            map_id=map_id,
            point_feature=point_feature,
            polygon_geojson=polygon_geojson,
            latitude=obj.click_latitude,
            longitude=obj.click_longitude,
        )

    watershed_polygon_map.short_description = 'Watershed Polygon Map'
    
    def id_display(self, obj):
        """Display ID with coordinates in a readable format"""
        return f"{str(obj.id)[:8]}... ({obj.click_latitude:.4f}, {obj.click_longitude:.4f})"
    id_display.short_description = 'Watershed ID (Location)'


@admin.register(ProcessingLog)
class ProcessingLogAdmin(admin.ModelAdmin):
    """Admin interface for processing logs"""
    
    list_display = (
        'watershed_id_display',
        'step',
        'level',
        'timestamp',
    )
    
    list_filter = (
        'level',
        'step',
        'timestamp',
    )
    
    search_fields = (
        'watershed__id',
        'step',
        'message',
    )
    
    readonly_fields = (
        'watershed',
        'step',
        'message',
        'level',
        'timestamp',
        'duration_ms',
    )
    
    # Disable deletion
    def has_delete_permission(self, request, obj=None):
        return False
    
    # Disable addition
    def has_add_permission(self, request):
        return False
    
    def watershed_id_display(self, obj):
        """Display related watershed ID"""
        return f"{str(obj.watershed.id)[:8]}..."
    watershed_id_display.short_description = 'Watershed'


@admin.register(UserSession)
class UserSessionAdmin(admin.ModelAdmin):
    """Admin interface for user sessions"""
    
    list_display = (
        'session_key_display',
        'ip_address',
        'total_watersheds',
        'successful_watersheds',
        'last_activity',
    )
    
    list_filter = (
        'last_activity',
        'created_at',
    )
    
    search_fields = (
        'session_key',
        'ip_address',
    )
    
    readonly_fields = (
        'session_key',
        'ip_address',
        'user_agent',
        'total_watersheds',
        'successful_watersheds',
        'last_activity',
        'created_at',
    )
    
    # Disable deletion
    def has_delete_permission(self, request, obj=None):
        return False
    
    # Disable addition
    def has_add_permission(self, request):
        return False
    
    def session_key_display(self, obj):
        """Display session key truncated"""
        return f"{obj.session_key[:16]}..."
    session_key_display.short_description = 'Session Key'
