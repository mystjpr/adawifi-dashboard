from django.contrib import admin
from .models import Location, PaketVoucher, VoucherRecord


@admin.register(Location)
class LocationAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'host', 'port', 'use_ssl', 'hotspot_dns', 'is_active')
    list_filter = ('use_ssl', 'is_active')
    search_fields = ('name', 'code', 'host')


@admin.register(PaketVoucher)
class PaketVoucherAdmin(admin.ModelAdmin):
    list_display = ('name', 'location', 'prefix', 'code_length', 'durasi_label', 'harga', 'is_active')
    list_filter = ('location', 'is_active')
    search_fields = ('name', 'prefix')


@admin.register(VoucherRecord)
class VoucherRecordAdmin(admin.ModelAdmin):
    list_display = ('code', 'location', 'paket_name', 'harga', 'last_state', 'batch_tag', 'is_simulated', 'created_at')
    list_filter = ('location', 'last_state', 'is_simulated', 'created_at')
    search_fields = ('code', 'batch_tag', 'paket_name')
    readonly_fields = ('created_at', 'updated_at')