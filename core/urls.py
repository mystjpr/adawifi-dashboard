from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import path
from hotspot import views

urlpatterns = [
    path('admin/', admin.site.urls),
    path('login/', auth_views.LoginView.as_view(template_name='hotspot/login.html'), name='login'),
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),
    path('', views.voucher_dashboard, name='voucher_dashboard'),
    path('export/', views.export_vouchers, name='export_vouchers'),
    path('delete-batch/', views.delete_batch, name='delete_batch'),
    path('kick-user/', views.kick_active_user, name='kick_active_user'),
]