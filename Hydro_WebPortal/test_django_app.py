from django.core.wsgi import get_wsgi_application
import os
import django
from django.conf import settings
from django.http import HttpResponse
from django.urls import path

# Configure minimal Django settings
if not settings.configured:
    settings.configure(
        DEBUG=True,
        SECRET_KEY='your-secret-key',
        ROOT_URLCONF=__name__,
        ALLOWED_HOSTS=['*'],
        MIDDLEWARE=[
            'django.middleware.common.CommonMiddleware',
        ]
    )

# Define a simple URL pattern
def home(request):
    return HttpResponse('Django test is working!')

urlpatterns = [
    path('', home),
]

# Initialize Django
django.setup()

# Create a WSGI application
application = get_wsgi_application()
