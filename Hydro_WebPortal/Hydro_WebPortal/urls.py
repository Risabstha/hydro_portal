from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from django.views.generic.base import RedirectView
from . import views
from django.urls import path
from django.http import HttpResponse
urlpatterns = [
    # Add favicon.ico at root level
    path('favicon.ico', RedirectView.as_view(url=settings.STATIC_URL + 'images/APN-logo.png', permanent=True)),
    path('admin/', admin.site.urls),
    path('', views.home, name='home'),
    path('delineation/', include('delineation.urls', namespace='delineation')),
    path('discharge-prediction/', include('discharge_prediction.urls', namespace='discharge_prediction')),
    path('users/', include('users.urls', namespace='users')),  # Include the users app URLs
]

# Serve static and media files in development
if settings.DEBUG:
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

# Custom error handlers
handler404 = 'delineation.views.handler404'
handler500 = 'delineation.views.handler500'
from django.http import HttpResponse

def debug_view(request):
    host = request.META.get('HTTP_HOST', 'None')
    server_name = request.META.get('SERVER_NAME', 'None')
    server_port = request.META.get('SERVER_PORT', 'None')
    allowed_hosts = settings.ALLOWED_HOSTS
    remote_addr = request.META.get('REMOTE_ADDR', 'None')
    x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR', 'None')
    
    html = f"""
    <html>
    <head><title>Debug Info</title></head>
    <body>
        <h1>Debug Information</h1>
        <ul>
            <li>HTTP_HOST: {host}</li>
            <li>SERVER_NAME: {server_name}</li>
            <li>SERVER_PORT: {server_port}</li>
            <li>ALLOWED_HOSTS: {allowed_hosts}</li>
            <li>REMOTE_ADDR: {remote_addr}</li>
            <li>X-Forwarded-For: {x_forwarded_for}</li>
        </ul>
    </body>
    </html>
    """
    return HttpResponse(html)
def simple_view(request):
    return HttpResponse("Django is working!")
# Add this to the urlpatterns list in urls.
urlpatterns.append(path('test/', simple_view))
