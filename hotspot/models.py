from django.db import models

# Create your models here.
from django.db import models


class Location(models.Model):
    name = models.CharField(max_length=100, verbose_name="Nama Site")
    code = models.SlugField(max_length=30, unique=True, verbose_name="Kode Site")
    host = models.CharField(max_length=255, verbose_name="Host / tunnel.id")
    port = models.PositiveIntegerField(default=8729, verbose_name="Port API / API-SSL")
    username = models.CharField(max_length=100, default='django-api')
    password = models.CharField(max_length=100, blank=True, default='')
    use_ssl = models.BooleanField(
        default=True,
        verbose_name="Gunakan API-SSL (Port 8729)",
        help_text="Aktifkan untuk koneksi aman via tunnel.id dari PythonAnywhere."
    )
    plaintext_login = models.BooleanField(default=True)
    hotspot_dns = models.CharField(max_length=120, default='adawifi.net', verbose_name="DNS Login Hotspot")
    wifi_ssid = models.CharField(max_length=100, default='AdaWiFi', verbose_name="Nama WiFi")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']
        verbose_name = "Site / Router MikroTik"
        verbose_name_plural = "Daftar Site / Router"

    def __str__(self):
        proto = "SSL" if self.use_ssl else "PLAIN"
        return f"{self.name} ({self.host}:{self.port} [{proto}])"


class PaketVoucher(models.Model):
    BADGE_CHOICES = [
        ('info', 'Biru Muda (Info)'),
        ('primary', 'Biru (Primary)'),
        ('success', 'Hijau (Success)'),
        ('accent', 'Teal (Accent)'),
        ('secondary', 'Abu-abu (Secondary)'),
        ('warning', 'Kuning (Warning)'),
    ]

    location = models.ForeignKey(
        Location,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='pakets',
        help_text="Kosongkan agar paket berlaku untuk semua site."
    )
    name = models.CharField(max_length=100, verbose_name="Nama Paket / Profile CHR")
    prefix = models.CharField(max_length=12)
    code_length = models.PositiveSmallIntegerField(default=4)
    durasi_label = models.CharField(max_length=40, verbose_name="Label Durasi")
    harga = models.PositiveIntegerField(verbose_name="Harga (Rp)")
    badge = models.CharField(max_length=20, choices=BADGE_CHOICES, default='primary')
    sort_order = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['sort_order', 'harga', 'name']
        verbose_name = "Paket Voucher"
        verbose_name_plural = "Daftar Paket Voucher"

    def __str__(self):
        loc_label = self.location.name if self.location else "Semua Site"
        return f"{self.name} — Rp {self.harga:,} ({loc_label})"


class VoucherRecord(models.Model):
    STATE_CHOICES = [
        ('waiting', 'Siap Pakai'),
        ('running-active', 'Sedang Dipakai'),
        ('running', 'Terpakai (Habis Limit)'),
        ('used', 'Expired'),
    ]

    location = models.ForeignKey(Location, on_delete=models.CASCADE, related_name='vouchers')
    paket = models.ForeignKey(PaketVoucher, on_delete=models.SET_NULL, null=True, blank=True, related_name='vouchers')
    code = models.CharField(max_length=40, db_index=True)
    paket_name = models.CharField(max_length=100)
    durasi_label = models.CharField(max_length=40, default='-')
    badge = models.CharField(max_length=20, default='primary')
    harga = models.PositiveIntegerField(default=0)
    batch_tag = models.CharField(max_length=60, db_index=True)
    last_state = models.CharField(max_length=20, choices=STATE_CHOICES, default='waiting', db_index=True)
    is_simulated = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at', '-id']
        unique_together = [('location', 'code')]
        verbose_name = "Arsip Voucher"
        verbose_name_plural = "Arsip & Status Voucher"

    def __str__(self):
        return f"{self.code} — {self.location.name} ({self.last_state})"