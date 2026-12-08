from django.urls import path

from . import views

app_name = 'mobile_api'

urlpatterns = [
    path('auth/csrf/', views.csrf_token, name='csrf'),
    path('auth/login/', views.LoginView.as_view(), name='login'),
    path('auth/me/', views.me, name='me'),
    path('auth/logout/', views.sign_out, name='logout'),
    path('repairs/', views.repair_list, name='repairs'),
    path('mitra/me/', views.mitra_me, name='mitra-me'),
    path('mitra/<int:pk>/', views.mitra_detail, name='mitra-detail'),
    path('locations/mitra/', views.mitra_nearby, name='mitra-nearby'),
    path('impact/', views.impact_summary, name='impact'),

    path('reviews/', views.review_list, name='reviews'),
    path('reviews/pending/', views.pending_reviews, name='pending-reviews'),
    path('reviews/<int:pk>/', views.review_detail, name='review-detail'),
    path('mitra/<int:pk>/reviews/', views.mitra_reviews, name='mitra-reviews'),
    
]
