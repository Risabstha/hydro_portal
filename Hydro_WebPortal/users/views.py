from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import login, authenticate, logout
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.urls import reverse
from django.db.models import Q
from django.views.decorators.csrf import csrf_protect, csrf_exempt
from .forms import UserRegistrationForm, UserProfileForm, CustomLoginForm
from .models import User, StationAccess
from discharge_prediction.models import DischargeStation


@csrf_protect
def user_login(request):
    """View for user login"""
    # Check if user has just logged out, but only for initial page loads, not for form submissions
    logged_out = False
    if request.method == 'GET' and 'logged_out_successfully' in request.session:
        logged_out = request.session.pop('logged_out_successfully', False)
    
    if request.method == 'POST':
        form = CustomLoginForm(request, data=request.POST)
        if form.is_valid():
            email = form.cleaned_data.get('username')  # In AuthenticationForm, username field is used for email
            password = form.cleaned_data.get('password')
            remember_me = request.POST.get('remember', False)
            user = authenticate(request, username=email, password=password)
            
            if user is not None and user.is_approved:
                login(request, user)
                
                # Set session expiry based on remember_me
                if not remember_me:
                    # Session expires when browser is closed
                    request.session.set_expiry(0)
                # If remember_me is True, Django will use the default session expiry (2 weeks)
                
                next_url = request.GET.get('next', reverse('discharge_prediction:dashboard'))
                return redirect(next_url)
            else:
                messages.error(request, 'Login failed. Please check your credentials or account approval status.')
    else:
        form = CustomLoginForm()
    
    return render(request, 'users/login.html', {'form': form, 'logged_out': logged_out})


def user_logout(request):
    """View for user logout"""
    logout(request)
    
    # Store logout success in session instead of using messages framework
    # This prevents the message from showing up on login form
    request.session['logged_out_successfully'] = True
    
    return redirect('home')


def register(request):
    """View for user registration"""
    if request.user.is_authenticated:
        return redirect('discharge_prediction:dashboard')
    
    if request.method == 'POST':
        form = UserRegistrationForm(request.POST)
        if form.is_valid():
            user = form.save(commit=False)
            user.is_approved = False  # User needs to be approved
            user.save()
            # Assign selected station to user
            selected_station = form.cleaned_data['station']
            from .models import StationAccess
            StationAccess.objects.create(
                user=user,
                station=selected_station,
                access_level='viewer',
                granted_by=None  # Or set to an admin user if available
            )
            messages.success(request, 'Your account has been created and is pending approval. An administrator will review your registration.')
            return redirect('users:login')
    else:
        form = UserRegistrationForm()
    return render(request, 'users/register.html', {'form': form})


@login_required
def profile(request):
    """View for user profile management"""
    if request.method == 'POST':
        form = UserProfileForm(request.POST, instance=request.user)
        if form.is_valid():
            form.save()
            messages.success(request, 'Your profile has been updated successfully.')
            return redirect('users:profile')
    else:
        form = UserProfileForm(instance=request.user)
    
    # Get stations user has access to
    user_stations = DischargeStation.objects.filter(
        user_accesses__user=request.user
    ).order_by('name')
    
    context = {
        'form': form,
        'user_stations': user_stations
    }
    
    return render(request, 'users/profile.html', context)


@login_required
def my_stations(request):
    """View for displaying all stations the user has access to"""
    # If user is admin, show all stations
    if request.user.is_superuser or request.user.is_staff:
        stations = DischargeStation.objects.all().order_by('name')
    else:
        # Otherwise show only stations with access
        stations = DischargeStation.objects.filter(
            user_accesses__user=request.user
        ).order_by('name')
    
    context = {
        'stations': stations
    }
    
    return render(request, 'users/my_stations.html', context)
