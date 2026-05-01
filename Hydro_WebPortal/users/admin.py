from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.utils.translation import gettext_lazy as _
from .models import User, StationAccess


class StationAccessInline(admin.TabularInline):
    model = StationAccess
    extra = 1
    fk_name = 'user'


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    """Define admin model for custom User model with email as the username field."""

    fieldsets = (
        (None, {'fields': ('email', 'password')}),
        (_('Personal info'), {'fields': ('first_name', 'last_name', 'organization', 'phone_number')}),
        (_('Permissions'), {'fields': ('is_active', 'is_approved', 'is_staff', 'is_superuser',
                                       'groups', 'user_permissions')}),
        (_('Important dates'), {'fields': ('last_login', 'date_joined')}),
    )
    add_fieldsets = (
        (None, {
            'classes': ('wide',),
            'fields': ('email', 'password1', 'password2'),
        }),
    )
    list_display = ('email', 'first_name', 'last_name', 'organization', 'is_approved', 'is_staff')
    search_fields = ('email', 'first_name', 'last_name', 'organization')
    ordering = ('email',)
    inlines = [StationAccessInline]
    actions = ['approve_users']

    def approve_users(self, request, queryset):
        queryset.update(is_approved=True)
    approve_users.short_description = "Approve selected users"


@admin.register(StationAccess)
class StationAccessAdmin(admin.ModelAdmin):
    list_display = ('user', 'station', 'access_level', 'granted_at', 'granted_by')
    list_filter = ('access_level', 'station')
    search_fields = ('user__email', 'station__name')
    raw_id_fields = ('user', 'station', 'granted_by')
