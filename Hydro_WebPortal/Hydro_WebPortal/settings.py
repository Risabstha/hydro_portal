"""
Production settings for Hydro_WebPortal project on cPanel
"""
import os
from pathlib import Path

def load_env_file(env_file_path: Path):
    if not env_file_path.exists():
        return
    with open(env_file_path, 'r', encoding='utf-8') as env_file:
        for line in env_file:
            line = line.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            key, value = line.split('=', 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            os.environ.setdefault(key, value)


def get_env(name, default=None, cast=None):
    value = os.environ.get(name, default)
    if value is None:
        raise ValueError(f"Missing required environment variable: {name}")
    if cast and value is not None:
        try:
            return cast(value)
        except (TypeError, ValueError):
            return default
    return value


def get_env_bool(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return str(value).strip().lower() in ('1', 'true', 'yes', 'on')


env_file = Path(__file__).resolve().parent.parent / '.env.production'
load_env_file(env_file)

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = get_env('SECRET_KEY', default='django-insecure-dev-fallback-key')

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = get_env_bool('DEBUG', default=False)

ALLOWED_HOSTS = [
    host.strip()
    for host in get_env('ALLOWED_HOSTS', default='aws.antarikchya.org.np').split(',')
    if host.strip()
]

# Application definition
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.gis',  # For GeoDjango support
    'rest_framework',  # Django REST Framework
    'users',  # Custom user app
    'delineation',
    'discharge_prediction',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',  # For static files
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'Hydro_WebPortal.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [os.path.join(BASE_DIR, 'templates')],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'django.template.context_processors.csrf',
            ],
        },
    },
]

WSGI_APPLICATION = 'Hydro_WebPortal.wsgi.application'

# Database configuration for production
DATABASES = {
    'default': {
        'ENGINE': get_env('DB_ENGINE', default='django.contrib.gis.db.backends.postgis'),
        'NAME': get_env('DB_NAME', default='hydro'),
        'USER': get_env('DB_USER', default='postgres'),
        'PASSWORD': get_env('DB_PASSWORD', default=''),
        'HOST': get_env('DB_HOST', default='localhost'),
        'PORT': get_env('DB_PORT', default='5432'),
    }
}

# Uncomment if using multiple databases with the custom router
# DATABASE_ROUTERS = ['Hydro_WebPortal.routers.DatabaseRouter']

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]

# Internationalization
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True

# GDAL and GEOS settings - these paths will need to be updated for cPanel

import platform

if platform.system() == 'Windows':
    venv_osgeo_path = BASE_DIR.parent / '.venv' / 'Lib' / 'site-packages' / 'osgeo'
    if venv_osgeo_path.exists():
        GDAL_LIBRARY_PATH = str(venv_osgeo_path / 'gdal.dll')
        GEOS_LIBRARY_PATH = str(venv_osgeo_path / 'geos_c.dll')
        os.environ.setdefault('PROJ_LIB', str(venv_osgeo_path / 'data' / 'proj'))
        os.environ.setdefault('GDAL_DATA', str(venv_osgeo_path / 'data' / 'gdal'))
    else:
        GDAL_LIBRARY_PATH = get_env('GDAL_LIBRARY_PATH', default=r'/usr/lib/x86_64-linux-gnu/libgdal.so')
        GEOS_LIBRARY_PATH = get_env('GEOS_LIBRARY_PATH', default=r'/usr/lib/x86_64-linux-gnu/libgeos_c.so')
else:
    GDAL_LIBRARY_PATH = get_env('GDAL_LIBRARY_PATH', default='/usr/lib/x86_64-linux-gnu/libgdal.so')
    GEOS_LIBRARY_PATH = get_env('GEOS_LIBRARY_PATH', default='/usr/lib/x86_64-linux-gnu/libgeos_c.so')

# Static files configuration
STATIC_URL = '/static/'
STATIC_ROOT = os.path.join(BASE_DIR, 'staticfiles')
STATICFILES_DIRS = [os.path.join(BASE_DIR, 'static')]
STATICFILES_STORAGE = 'whitenoise.storage.CompressedManifestStaticFilesStorage'

# Media files configuration
MEDIA_URL = '/media/'
MEDIA_ROOT = os.path.join(BASE_DIR, 'media')

# Data paths
DATA_ROOT = BASE_DIR / 'data'
RASTER_DATA_PATH = DATA_ROOT / 'raster'
SHAPE_DATA_PATH = DATA_ROOT / 'shp'
MERIT_CATCHMENTS_PATH = SHAPE_DATA_PATH / 'merit_catchments' / 'cat_pfaf_45_MERIT_Hydro_v07_Basins_v01.shp'
MERIT_RIVERS_PATH = SHAPE_DATA_PATH / 'merit_rivers' / 'riv_pfaf_45_MERIT_Hydro_v07_Basins_v01.shp'
BASINS_LEVEL2_PATH = SHAPE_DATA_PATH / 'basins_level2' / 'merit_hydro_vect_level2.shp'
CATCHMENTS_SIMPLIFIED_PATH = SHAPE_DATA_PATH / 'catchments_simplified' / 'cat_pfaf_45_MERIT_Hydro_v07_Basins_v01.shp'

# Session settings
SESSION_COOKIE_AGE = 3600  # 1 hour
SESSION_SAVE_EVERY_REQUEST = True
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_COOKIE_SECURE = True  # Enforce HTTPS for sessions

# Security settings
CSRF_COOKIE_SECURE = False  # Enforce HTTPS for CSRF
CSRF_COOKIE_HTTPONLY = False
# CSRF_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SAMESITE = None  # Completely disable SameSite
CSRF_COOKIE_DOMAIN = None
CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in get_env('CSRF_TRUSTED_ORIGINS', default='https://aws.antarikchya.org.np').split(',')
    if origin.strip()
]

CSRF_HEADER_NAME = 'HTTP_X_CSRFTOKEN'  # Explicit header name


# Custom user model
AUTH_USER_MODEL = 'users.User'

# Authentication settings
LOGIN_REDIRECT_URL = 'discharge_prediction:dashboard'
LOGIN_URL = 'users:login'
LOGOUT_REDIRECT_URL = 'home'

# Email settings
EMAIL_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'
EMAIL_HOST = get_env('EMAIL_HOST', default='smtp.gmail.com')
EMAIL_PORT = get_env('EMAIL_PORT', default=587, cast=int)
EMAIL_USE_TLS = True
EMAIL_HOST_USER = get_env('EMAIL_HOST_USER', default='antarikchya@gmail.com')
EMAIL_HOST_PASSWORD = get_env('EMAIL_HOST_PASSWORD', default='wifo lsqx upnf tkav')
DEFAULT_FROM_EMAIL = get_env('DEFAULT_FROM_EMAIL', default='Hydro Portal <antarikchya@gmail.com>')

# Password reset timeout (24 hours)
PASSWORD_RESET_TIMEOUT = 24 * 3600

# Logging configuration
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'verbose': {
            'format': '{levelname} {asctime} {module} {process:d} {thread:d} {message}',
            'style': '{',
        },
    },
    'handlers': {
        'file': {
            'level': 'INFO',
            'class': 'logging.FileHandler',
            'filename': os.path.join(BASE_DIR, 'django_production.log'),
            'formatter': 'verbose',
        },
    },
    'loggers': {
        'django': {
            'handlers': ['file'],
            'level': 'INFO',
            'propagate': True,
        },
        'delineation': {
            'handlers': ['file'],
            'level': 'INFO',
            'propagate': True,
        },
        'discharge_prediction': {
            'handlers': ['file'],
            'level': 'INFO',
            'propagate': True,
        },
    },
}

# ERA5 Configuration
ERA5_API_KEY = get_env('CDS_API_KEY', default=None)

# Additional security settings for production
SECURE_BROWSER_XSS_FILTER = True
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = 'DENY'
SECURE_HSTS_SECONDS = 31536000  # 1 year
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True
SECURE_SSL_REDIRECT = False

# Default primary key field type
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'