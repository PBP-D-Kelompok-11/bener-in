from django.urls import path

from . import repair_views, views, saved_views
from . import geocode, profile

from .registration import RegisterView, registration_terms

app_name = 'mobile_api'

urlpatterns = [
    path('auth/address-search/', geocode.search_address, name='address-search'),
    path('auth/pin-address/', geocode.pin_address, name='pin-address'),
    path('auth/csrf/', views.csrf_token, name='csrf'),
    path('auth/terms/', registration_terms, name='registration-terms'),
    path('auth/register/', RegisterView.as_view(), name='register'),
    path(
        'auth/register/validate/',
        RegisterView.as_view(validate_only=True),
        name='validate-registration',
    ),
    path('mitra/me/', views.mitra_me, name='my-mitra-profile'),
    path('auth/login/', views.LoginView.as_view(), name='login'),
    path('auth/me/profile/', profile.my_profile, name='my-profile'),
    path('auth/me/', views.me, name='me'),
    path('auth/logout/', views.sign_out, name='logout'),
    path('repairs/', views.repair_list, name='repairs'),
    path('repairs/<int:pk>/', repair_views.repair_detail, name='repair-detail'),
    path('repairs/<int:pk>/cancel/', repair_views.repair_cancel, name='repair-cancel'),
    path('repairs/<int:pk>/transition/', repair_views.repair_transition, name='repair-transition'),
    path('mitra/me/', views.mitra_me, name='mitra-me'),
    path('mitra/<int:pk>/', views.mitra_detail, name='mitra-detail'),
    path('locations/mitra/', views.mitra_nearby, name='mitra-nearby'),
    path('impact/', views.impact_summary, name='impact'),

    path('reviews/', views.review_list, name='reviews'),
    path('reviews/pending/', views.pending_reviews, name='pending-reviews'),
    path('reviews/<int:pk>/', views.review_detail, name='review-detail'),
    path('mitra/<int:pk>/reviews/', views.mitra_reviews, name='mitra-reviews'),

    path('saved-places/', saved_views.saved_list, name='saved-places'),
    path('saved-places/<int:pk>/', saved_views.saved_detail, name='saved-place-detail'),
]
