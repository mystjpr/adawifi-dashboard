import csv
import json
from datetime import datetime
from collections import Counter
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill

from .models import Location, PaketVoucher, VoucherRecord
from .services import (
    create_vouchers_for_location,
    delete_batch_on_location,
    fetch_active_users_only,
    is_simulation_mode,
    sync_location_and_get_active,
)


def _get_location_pakets(location):
    if location is None:
        return PaketVoucher.objects.filter(is_active=True).order_by('sort_order', 'harga')
    return PaketVoucher.objects.filter(is_active=True).filter(
        Q(location=location) | Q(location__isnull=True)
    ).order_by('sort_order', 'harga')


def _format_voucher_rows(records_qs):
    rows = []
    batches = set()
    paket_stock_counts = Counter()
    paket_used_counts = Counter()
    total_stok_rp = 0
    total_terjual_rp = 0

    for idx, r in enumerate(records_qs):
        batches.add(r.batch_tag)

        if r.last_state == 'running-active':
            display_state = 'running-active'
            status_label = 'Sedang Dipakai'
            is_sold = True
        elif r.last_state == 'running':
            display_state = 'expired'
            status_label = 'Terpakai (Habis)'
            is_sold = True
        elif r.last_state == 'used':
            display_state = 'expired'
            status_label = 'Expired'
            is_sold = True
        else:
            display_state = 'waiting'
            status_label = 'Siap Pakai'
            is_sold = False

        if is_sold:
            paket_used_counts[r.paket_name] += 1
            total_terjual_rp += r.harga
        else:
            paket_stock_counts[r.paket_name] += 1
            total_stok_rp += r.harga

        rows.append({
            'index': idx,
            'id': r.id,
            'code': r.code,
            'location_name': r.location.name,
            'hotspot_dns': r.location.hotspot_dns,
            'wifi_ssid': r.location.wifi_ssid,
            'paket': r.paket_name,
            'durasi': r.durasi_label,
            'badge': r.badge,
            'harga': r.harga,
            'state': display_state,
            'status_label': status_label,
            'is_sold': is_sold,
            'batch': r.batch_tag,
        })

    return rows, batches, paket_stock_counts, paket_used_counts, total_stok_rp, total_terjual_rp


@login_required
def voucher_dashboard(request):
    locations = list(Location.objects.filter(is_active=True))
    selected_loc_param = request.GET.get('location', 'all')
    selected_location = None

    if selected_loc_param != 'all' and locations:
        try:
            selected_location = Location.objects.filter(id=int(selected_loc_param), is_active=True).first()
        except (TypeError, ValueError):
            selected_location = None

    filter_batch = request.GET.get('batch', '')
    selected_paket_id = request.GET.get('paket', '')

    pakets = list(_get_location_pakets(selected_location))
    if not selected_paket_id and pakets:
        selected_paket_id = str(pakets[0].id)

    target_locations = [selected_location] if selected_location else locations
    site_statuses = []
    active_users = []
    online_count = 0
    sys_info = {'cpu': '0', 'uptime': '-', 'board': 'CHR', 'version': 'v7'}

    for loc in target_locations:
        loc_pakets = {p.name: p for p in _get_location_pakets(loc)}
        try:
            snap = sync_location_and_get_active(loc, loc_pakets)
            online_count += 1
            sys_info = snap['sys_info']
            active_users.extend(snap['active_users'])
            site_statuses.append({
                'id': loc.id,
                'name': loc.name,
                'host': snap['host'],
                'use_ssl': loc.use_ssl,
                'online': True,
                'cpu': snap['sys_info']['cpu'],
                'uptime': snap['sys_info']['uptime'],
                'error': '',
            })
        except Exception as e:
            site_statuses.append({
                'id': loc.id,
                'name': loc.name,
                'host': f"{loc.host}:{loc.port}",
                'use_ssl': loc.use_ssl,
                'online': False,
                'cpu': '-',
                'uptime': '-',
                'error': str(e),
            })

    records_qs = VoucherRecord.objects.select_related('location')
    if selected_location:
        records_qs = records_qs.filter(location=selected_location)

    all_records = list(records_qs)
    filtered_records = [r for r in all_records if not filter_batch or r.batch_tag == filter_batch]

    vouchers, _, _, _, _, _ = _format_voucher_rows(filtered_records)
    _, all_batches, all_stock_counts, all_used_counts, total_stok_rp, total_terjual_rp = _format_voucher_rows(all_records)

    total_vouchers = len(all_records)
    total_stock_count = sum(all_stock_counts.values())
    total_used_count = sum(all_used_counts.values())
    usage_percent = round((total_used_count / total_vouchers) * 100, 1) if total_vouchers > 0 else 0

    paket_cards = []
    for p in pakets:
        stock_p = all_stock_counts.get(p.name, 0)
        used_p = all_used_counts.get(p.name, 0)
        total_p = stock_p + used_p
        pct_p = round((used_p / total_p) * 100, 1) if total_p > 0 else 0
        paket_cards.append({
            'id': p.id,
            'name': p.name,
            'prefix': p.prefix,
            'harga': p.harga,
            'durasi': p.durasi_label,
            'badge': p.badge,
            'stock_count': stock_p,
            'used_count': used_p,
            'used_rp': used_p * p.harga,
            'usage_percent': pct_p,
        })

    site_summaries = []
    for loc in locations:
        loc_recs = [r for r in all_records if r.location_id == loc.id] if not selected_location else all_records
        if selected_location and selected_location.id != loc.id:
            continue
        loc_used_rp = sum(r.harga for r in loc_recs if r.last_state in ('running-active', 'running', 'used'))
        loc_stock_rp = sum(r.harga for r in loc_recs if r.last_state == 'waiting')
        site_summaries.append({
            'id': loc.id,
            'name': loc.name,
            'total_count': len(loc_recs),
            'used_rp': loc_used_rp,
            'stock_rp': loc_stock_rp,
        })

    chart_payload = {
        'labels': [p['name'] for p in paket_cards],
        'stock_counts': [p['stock_count'] for p in paket_cards],
        'used_counts': [p['used_count'] for p in paket_cards],
    }

    return render(request, 'hotspot/dashboard.html', {
        'simulation_mode': is_simulation_mode(),
        'locations': locations,
        'selected_location': selected_location,
        'selected_loc_param': str(selected_location.id) if selected_location else 'all',
        'site_statuses': site_statuses,
        'router_online': online_count > 0,
        'online_site_count': online_count,
        'total_site_count': len(target_locations),
        'sys_info': sys_info,
        'paket_cards': paket_cards,
        'selected_paket_id': selected_paket_id,
        'vouchers': vouchers,
        'active_users': active_users,
        'batches': sorted(all_batches, reverse=True),
        'filter_batch': filter_batch,
        'total_vouchers': total_vouchers,
        'total_stock_count': total_stock_count,
        'total_used_count': total_used_count,
        'usage_percent': usage_percent,
        'total_estimasi': total_stok_rp,
        'total_terjual': total_terjual_rp,
        'site_summaries': site_summaries,
        'chart_payload': chart_payload,
        'last_updated': datetime.now().strftime('%H:%M:%S'),
    })


@login_required
@require_POST
def generate_voucher_chunk(request):
    try:
        payload = json.loads(request.body.decode('utf-8'))
    except Exception:
        return JsonResponse({'ok': False, 'error': 'Payload request tidak valid.'}, status=400)

    location = Location.objects.filter(id=payload.get('location_id'), is_active=True).first()
    if not location:
        return JsonResponse({'ok': False, 'error': 'Site tujuan wajib dipilih.'}, status=400)

    paket = PaketVoucher.objects.filter(id=payload.get('paket_id'), is_active=True).first()
    if not paket:
        return JsonResponse({'ok': False, 'error': 'Paket voucher tidak ditemukan.'}, status=400)

    try:
        qty = max(1, min(int(payload.get('qty', 12)), 100))
    except (TypeError, ValueError):
        return JsonResponse({'ok': False, 'error': 'Jumlah voucher tidak valid.'}, status=400)

    char_mode = payload.get('char_mode', 'alnum')
    if char_mode not in ('alnum', 'num', 'alpha'):
        char_mode = 'alnum'

    custom_tag = str(payload.get('batch_tag', '')).strip().upper()
    batch_tag = custom_tag if custom_tag else f"{paket.prefix}_{datetime.now().strftime('%d%m%Y')}"

    try:
        codes, simulated = create_vouchers_for_location(location, paket, qty, batch_tag, char_mode)
        VoucherRecord.objects.bulk_create([
            VoucherRecord(
                location=location,
                paket=paket,
                code=code,
                paket_name=paket.name,
                durasi_label=paket.durasi_label,
                badge=paket.badge,
                harga=paket.harga,
                batch_tag=batch_tag,
                last_state='waiting',
                is_simulated=simulated,
            )
            for code in codes
        ])
        return JsonResponse({
            'ok': True,
            'created': len(codes),
            'batch_tag': batch_tag,
            'location_id': location.id,
            'paket_id': paket.id,
        })
    except Exception as e:
        return JsonResponse({'ok': False, 'error': f"Gagal membuat voucher di {location.name}: {e}"}, status=500)


@login_required
def active_users_api(request):
    loc_param = request.GET.get('location', 'all')
    if loc_param != 'all':
        locations = list(Location.objects.filter(id=loc_param, is_active=True))
    else:
        locations = list(Location.objects.filter(is_active=True))

    active_users = []
    online_count = 0
    sys_info = {'cpu': '0', 'uptime': '-'}

    for loc in locations:
        try:
            snap = fetch_active_users_only(loc)
            online_count += 1
            sys_info = snap['sys_info']
            active_users.extend(snap['active_users'])
        except Exception:
            continue

    return JsonResponse({
        'ok': True,
        'router_online': online_count > 0,
        'online_site_count': online_count,
        'total_site_count': len(locations),
        'sys_info': sys_info,
        'active_users': active_users,
        'active_count': len(active_users),
        'updated_at': datetime.now().strftime('%H:%M:%S'),
    })


@login_required
@require_POST
def seed_demo_data(request):
    if not is_simulation_mode():
        messages.error(request, "Data simulasi hanya bisa dibuat saat MIKROTIK_SIMULATION_MODE aktif.")
        return redirect(reverse('voucher_dashboard'))

    if Location.objects.exists():
        messages.info(request, "Site sudah tersedia di database.")
        return redirect(reverse('voucher_dashboard'))

    with transaction.atomic():
        Location.objects.create(
            name='Site Studio 2',
            code='studio-2',
            host='id-01.tunnel.id',
            port=8729,
            username='django-api',
            password='',
            use_ssl=True,
            hotspot_dns='adawifi.net',
            wifi_ssid='AdaWiFi Studio 2',
        )
        Location.objects.create(
            name='Site Warkop Timur',
            code='warkop-timur',
            host='id-02.tunnel.id',
            port=8729,
            username='django-api',
            password='',
            use_ssl=True,
            hotspot_dns='adawifi.net',
            wifi_ssid='AdaWiFi Timur',
        )

        default_pakets = [
            ('2 Jam Promo', 'P2D', 3, '2 Jam', 3000, 'info', 1),
            ('3 Jam', '3D', 4, '3 Jam', 5000, 'primary', 2),
            ('8 Jam', '8D', 4, '8 Jam', 10000, 'success', 3),
            ('3 Hari', '3HD', 4, '3 Hari', 25000, 'accent', 4),
            ('7 Hari', '7HD', 5, '7 Hari', 50000, 'secondary', 5),
            ('720 Jam', '1BD', 5, '30 Hari', 150000, 'warning', 6),
        ]
        for name, prefix, length, durasi, harga, badge, order in default_pakets:
            PaketVoucher.objects.create(
                location=None,
                name=name,
                prefix=prefix,
                code_length=length,
                durasi_label=durasi,
                harga=harga,
                badge=badge,
                sort_order=order,
            )

    messages.success(request, "Data simulasi awal (2 Site tunnel.id & 6 Paket) berhasil dibuat.")
    return redirect(reverse('voucher_dashboard'))


@login_required
def export_vouchers(request):
    fmt = request.GET.get('format', 'xlsx')
    loc_param = request.GET.get('location', 'all')
    filter_batch = request.GET.get('batch', '')
    timestamp = datetime.now().strftime('%Y%m%d_%H%M')
    batch_suffix = f"_{filter_batch}" if filter_batch else "_SEMUA"

    records_qs = VoucherRecord.objects.select_related('location')
    if loc_param != 'all':
        try:
            records_qs = records_qs.filter(location_id=int(loc_param))
        except (TypeError, ValueError):
            pass
    if filter_batch:
        records_qs = records_qs.filter(batch_tag=filter_batch)

    rows, _, _, _, _, _ = _format_voucher_rows(list(records_qs))

    if fmt == 'csv':
        response = HttpResponse(content_type='text/csv; charset=utf-8-sig')
        response['Content-Disposition'] = f'attachment; filename="Laporan_AdaWiFi{batch_suffix}_{timestamp}.csv"'
        writer = csv.writer(response)
        writer.writerow(['No', 'Site', 'Kode Voucher', 'Paket', 'Durasi', 'Harga (Rp)', 'Status', 'Kategori', 'Batch'])
        for idx, r in enumerate(rows, start=1):
            writer.writerow([
                idx, r['location_name'], r['code'], r['paket'], r['durasi'], r['harga'],
                r['status_label'], 'Terpakai' if r['is_sold'] else 'Stok Tersedia', r['batch']
            ])
        return response

    wb = openpyxl.Workbook()
    ws_sum = wb.active
    ws_sum.title = "Ringkasan per Site & Paket"
    header_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)

    ws_sum.append(["LAPORAN MULTI-SITE & STOK VOUCHER ADAWIFI"])
    ws_sum["A1"].font = Font(size=13, bold=True)
    ws_sum.append([f"Filter Batch: {filter_batch or 'Semua Batch'} | Dicetak: {datetime.now().strftime('%d-%m-%Y %H:%M')}"])
    ws_sum.append([])

    sum_headers = ["Site", "Paket", "Harga Satuan (Rp)", "Total Kode", "Siap Pakai", "Terpakai / Expired", "Omzet Terpakai (Rp)", "Nilai Sisa Stok (Rp)"]
    ws_sum.append(sum_headers)
    for col_idx in range(1, len(sum_headers) + 1):
        cell = ws_sum.cell(row=4, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")

    grouped = {}
    for r in rows:
        key = (r['location_name'], r['paket'], r['harga'])
        if key not in grouped:
            grouped[key] = {'total': 0, 'sold': 0}
        grouped[key]['total'] += 1
        if r['is_sold']:
            grouped[key]['sold'] += 1

    row_num = 5
    for (loc_name, paket_name, harga), counts in sorted(grouped.items()):
        total_qty = counts['total']
        sold_qty = counts['sold']
        stock_qty = total_qty - sold_qty
        ws_sum.append([
            loc_name, paket_name, harga, total_qty, stock_qty, sold_qty,
            sold_qty * harga, stock_qty * harga
        ])
        for c in (3, 7, 8):
            ws_sum.cell(row=row_num, column=c).number_format = '#,##0'
        row_num += 1

    if row_num > 5:
        ws_sum.append([
            "TOTAL KESELURUHAN", "", "",
            f"=SUM(D5:D{row_num-1})",
            f"=SUM(E5:E{row_num-1})",
            f"=SUM(F5:F{row_num-1})",
            f"=SUM(G5:G{row_num-1})",
            f"=SUM(H5:H{row_num-1})",
        ])
        for col_idx in range(1, 9):
            cell = ws_sum.cell(row=row_num, column=col_idx)
            cell.font = Font(bold=True)
            if col_idx in (7, 8):
                cell.number_format = '#,##0'

    ws_det = wb.create_sheet(title="Detail Voucher")
    det_headers = ["No", "Site", "Kode Voucher", "Paket", "Durasi", "Harga (Rp)", "Status", "Keterangan", "Batch"]
    ws_det.append(det_headers)
    for col_idx in range(1, len(det_headers) + 1):
        cell = ws_det.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font

    for idx, r in enumerate(rows, start=1):
        ws_det.append([
            idx, r['location_name'], r['code'], r['paket'], r['durasi'], r['harga'],
            r['status_label'], 'Terpakai' if r['is_sold'] else 'Stok Tersedia', r['batch']
        ])
        ws_det.cell(row=idx + 1, column=6).number_format = '#,##0'

    for sheet in (ws_sum, ws_det):
        for col in sheet.columns:
            max_len = max((len(str(cell.value or '')) for cell in col), default=10)
            sheet.column_dimensions[col[0].column_letter].width = min(max_len + 4, 32)

    response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = f'attachment; filename="Laporan_AdaWiFi{batch_suffix}_{timestamp}.xlsx"'
    wb.save(response)
    return response


@login_required
@require_POST
def delete_batch(request):
    target_batch = request.POST.get('batch_name', '')
    loc_param = request.POST.get('location', 'all')

    if not target_batch:
        messages.error(request, "Nama batch tidak valid.")
        return redirect(reverse('voucher_dashboard'))

    if loc_param != 'all':
        locations = list(Location.objects.filter(id=loc_param, is_active=True))
    else:
        locations = list(Location.objects.filter(is_active=True))

    total_deleted = 0
    for loc in locations:
        try:
            total_deleted += delete_batch_on_location(loc, target_batch)
        except Exception as e:
            messages.error(request, f"Gagal menghapus batch di {loc.name}: {e}")

    messages.success(request, f"Berhasil menghapus {total_deleted} voucher pada batch '{target_batch}'.")
    return redirect(f"{reverse('voucher_dashboard')}?location={loc_param}")