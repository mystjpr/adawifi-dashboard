from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import path
from hotspot import views

urlpatterns = [
    path('admin/', admin.site.urls),
    path('login/', auth_views.LoginView.as_view(template_name='hotspot/login.html'), name='login'),
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),
    path('', views.voucher_dashboard, name='voucher_dashboard'),
    path('api/generate-chunk/', views.generate_voucher_chunk, name='generate_voucher_chunk'),
    path('api/active-users/', views.active_users_api, name='active_users_api'),
    path('seed-demo/', views.seed_demo_data, name='seed_demo_data'),
    path('export/', views.export_vouchers, name='export_vouchers'),
    path('delete-batch/', views.delete_batch, name='delete_batch'),
]