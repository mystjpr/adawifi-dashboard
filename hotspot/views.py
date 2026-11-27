import csv
import random
import string
from datetime import datetime
from collections import Counter
from django.http import HttpResponse
from django.shortcuts import render, redirect
from django.contrib import messages
from django.contrib.auth.decorators import login_required
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment
import routeros_api

MIKROTIK_CONFIG = {
    'host': '192.168.138.1',
    'username': 'django-api',
    'password': 'satu2tiga',
    'port': 8728,
    'plaintext_login': True,
}

PAKET_VOUCHER = {
    '2 Jam Promo': {'prefix': 'P2D', 'length': 3, 'harga': 3000,   'durasi': '2 Jam',   'badge': 'info'},
    '3 Jam':       {'prefix': '3D',  'length': 4, 'harga': 5000,   'durasi': '3 Jam',   'badge': 'primary'},
    '8 Jam':       {'prefix': '8D',  'length': 4, 'harga': 10000,  'durasi': '8 Jam',   'badge': 'success'},
    '3 Hari':      {'prefix': '3HD', 'length': 4, 'harga': 25000,  'durasi': '3 Hari',  'badge': 'accent'},
    '7 Hari':      {'prefix': '7HD', 'length': 5, 'harga': 50000,  'durasi': '7 Hari',  'badge': 'secondary'},
    '720 Jam':     {'prefix': '1BD', 'length': 5, 'harga': 150000, 'durasi': '30 Hari', 'badge': 'warning'},
}

def get_api_connection():
    pool = routeros_api.RouterOsApiPool(**MIKROTIK_CONFIG)
    return pool, pool.get_api()

def generate_unique_code(prefix, length, existing_codes, char_mode='alnum'):
    if char_mode == 'num':
        chars = string.digits
    elif char_mode == 'alpha':
        chars = string.ascii_uppercase
    else:
        chars = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'

    while True:
        suffix = ''.join(random.choices(chars, k=length))
        code = f"{prefix}{suffix}"
        if code not in existing_codes:
            existing_codes.add(code)
            return code

def fetch_voucher_records(api, filter_batch=''):
    users_raw = api.get_resource('/user-manager/user').get()
    profiles_raw = api.get_resource('/user-manager/user-profile').get()
    profile_map = {
        p.get('user'): {
            'profile': p.get('profile', '-'),
            'state': p.get('state', 'waiting')
        }
        for p in profiles_raw
    }

    records = []
    batches = set()
    paket_counts = Counter()
    total_stok_rp = 0
    total_terjual_rp = 0

    for u in users_raw:
        uname = u.get('name', '')
        ubatch = u.get('comment', 'TANPA-BATCH') or 'TANPA-BATCH'
        p_info = profile_map.get(uname, {'profile': '-', 'state': 'waiting'})
        pname = p_info['profile']
        pstate = p_info['state']
        p_meta = PAKET_VOUCHER.get(pname, {'harga': 0, 'durasi': '-', 'badge': 'secondary'})

        batches.add(ubatch)
        paket_counts[pname] += 1

        is_sold = pstate in ('running-active', 'expired')
        if is_sold:
            total_terjual_rp += p_meta['harga']
        else:
            total_stok_rp += p_meta['harga']

        if not filter_batch or filter_batch == ubatch:
            records.append({
                'id': u.get('id'),
                'code': uname,
                'paket': pname,
                'state': pstate,
                'status_label': 'Aktif Dipakai' if pstate == 'running-active' else ('Expired' if pstate == 'expired' else 'Siap Pakai'),
                'is_sold': is_sold,
                'batch': ubatch,
                'harga': p_meta['harga'],
                'durasi': p_meta['durasi'],
                'badge': p_meta['badge'],
            })

    return records, batches, paket_counts, total_stok_rp, total_terjual_rp

@login_required
def voucher_dashboard(request):
    selected_paket = request.GET.get('paket', '3 Jam')
    filter_batch = request.GET.get('batch', '')
    char_mode = 'alnum'

    if request.method == 'POST':
        selected_paket = request.POST.get('paket', '3 Jam')
        qty = max(1, min(int(request.POST.get('qty', 12)), 200))
        char_mode = request.POST.get('char_mode', 'alnum')
        custom_tag = request.POST.get('batch_tag', '').strip().upper()

        info = PAKET_VOUCHER.get(selected_paket, PAKET_VOUCHER['3 Jam'])
        batch_tag = custom_tag if custom_tag else f"{info['prefix']}_{datetime.now().strftime('%d%m%Y')}"

        try:
            pool, api = get_api_connection()
            um_user = api.get_resource('/user-manager/user')
            um_user_profile = api.get_resource('/user-manager/user-profile')

            existing_codes = {u.get('name') for u in um_user.get()}

            for _ in range(qty):
                code = generate_unique_code(info['prefix'], info['length'], existing_codes, char_mode)
                um_user.add(name=code, comment=batch_tag)
                um_user_profile.add(user=code, profile=selected_paket)

            pool.disconnect()
            messages.success(request, f"Berhasil membuat {qty} voucher paket '{selected_paket}' (Batch: {batch_tag}).")
            return redirect(f"/?batch={batch_tag}")
        except Exception as e:
            messages.error(request, f"Gagal terhubung ke MikroTik CHR: {e}")

    router_online = False
    sys_info = {'cpu': '0', 'uptime': '-', 'board': 'CHR', 'version': 'v7'}
    all_vouchers = []
    active_users = []
    batches = set()
    paket_counts = Counter()
    total_stok_rp = 0
    total_terjual_rp = 0

    try:
        pool, api = get_api_connection()
        router_online = True

        res = api.get_resource('/system/resource').get()
        if res:
            sys_info = {
                'cpu': res[0].get('cpu-load', '0'),
                'uptime': res[0].get('uptime', '-'),
                'board': res[0].get('board-name', 'CHR'),
                'version': res[0].get('version', 'v7'),
            }

        all_vouchers, batches, paket_counts, total_stok_rp, total_terjual_rp = fetch_voucher_records(api, filter_batch)

        for act in api.get_resource('/ip/hotspot/active').get():
            b_in = round(int(act.get('bytes-in', 0)) / (1024 * 1024), 2)
            b_out = round(int(act.get('bytes-out', 0)) / (1024 * 1024), 2)
            active_users.append({
                'id': act.get('id'),
                'user': act.get('user', '-'),
                'address': act.get('address', '-'),
                'mac': act.get('mac-address', '-'),
                'uptime': act.get('uptime', '-'),
                'traffic': f"{b_out} MB / {b_in} MB",
            })

        pool.disconnect()
    except Exception as e:
        if request.method == 'GET':
            messages.warning(request, f"Mode Offline: Router CHR ({MIKROTIK_CONFIG['host']}) belum merespons ({e}).")

    chart_payload = {
        'labels': list(PAKET_VOUCHER.keys()),
        'counts': [paket_counts.get(k, 0) for k in PAKET_VOUCHER.keys()],
    }

    return render(request, 'hotspot/dashboard.html', {
        'router_online': router_online,
        'sys_info': sys_info,
        'paket_list': PAKET_VOUCHER,
        'vouchers': list(reversed(all_vouchers)),
        'active_users': active_users,
        'batches': sorted(batches, reverse=True),
        'filter_batch': filter_batch,
        'selected_paket': selected_paket,
        'total_vouchers': sum(paket_counts.values()),
        'total_estimasi': total_stok_rp,
        'total_terjual': total_terjual_rp,
        'chart_payload': chart_payload,
    })

@login_required
def export_vouchers(request):
    fmt = request.GET.get('format', 'xlsx')
    filter_batch = request.GET.get('batch', '')
    timestamp = datetime.now().strftime('%Y%m%d_%H%M')
    batch_suffix = f"_{filter_batch}" if filter_batch else "_SEMUA"

    try:
        pool, api = get_api_connection()
        records, _, _, _, _ = fetch_voucher_records(api, filter_batch)
        pool.disconnect()
    except Exception as e:
        messages.error(request, f"Gagal mengambil data laporan dari CHR: {e}")
        return redirect('voucher_dashboard')

    # EXPORT CSV (UTF-8 BOM agar rapi dibuka di Excel)
    if fmt == 'csv':
        response = HttpResponse(content_type='text/csv; charset=utf-8-sig')
        response['Content-Disposition'] = f'attachment; filename="Laporan_AdaWiFi{batch_suffix}_{timestamp}.csv"'
        writer = csv.writer(response)
        writer.writerow(['No', 'Kode Voucher', 'Paket', 'Durasi', 'Harga (Rp)', 'Status', 'Kategori Penjualan', 'Batch'])
        for idx, r in enumerate(records, start=1):
            writer.writerow([
                idx, r['code'], r['paket'], r['durasi'], r['harga'],
                r['status_label'], 'Terjual' if r['is_sold'] else 'Stok Tersedia', r['batch']
            ])
        return response

    # EXPORT EXCEL (.XLSX) DENGAN 2 SHEET (RINGKASAN & DETAIL)
    wb = openpyxl.Workbook()

    # Sheet 1: Ringkasan Penjualan per Paket
    ws_sum = wb.active
    ws_sum.title = "Ringkasan Penjualan"
    header_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)

    ws_sum.append(["LAPORAN PENJUALAN & STOK VOUCHER ADAWIFI"])
    ws_sum["A1"].font = Font(size=13, bold=True)
    ws_sum.append([f"Filter Batch: {filter_batch or 'Semua Batch'} | Dicetak: {datetime.now().strftime('%d-%m-%Y %H:%M')}"])
    ws_sum.append([])

    sum_headers = ["Paket", "Harga Satuan (Rp)", "Total Kode", "Stok Siap Pakai", "Terjual / Terpakai", "Omzet Terjual (Rp)", "Nilai Sisa Stok (Rp)"]
    ws_sum.append(sum_headers)
    for col_idx in range(1, len(sum_headers) + 1):
        cell = ws_sum.cell(row=4, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")

    row_num = 5
    for paket_name, meta in PAKET_VOUCHER.items():
        p_items = [r for r in records if r['paket'] == paket_name]
        total_qty = len(p_items)
        sold_qty = sum(1 for r in p_items if r['is_sold'])
        stock_qty = total_qty - sold_qty
        sold_rp = sold_qty * meta['harga']
        stock_rp = stock_qty * meta['harga']

        ws_sum.append([paket_name, meta['harga'], total_qty, stock_qty, sold_qty, sold_rp, stock_rp])
        for c in (2, 6, 7):
            ws_sum.cell(row=row_num, column=c).number_format = '#,##0'
        row_num += 1

    # Baris Total
    ws_sum.append([
        "TOTAL KESELURUHAN", "",
        f"=SUM(C5:C{row_num-1})",
        f"=SUM(D5:D{row_num-1})",
        f"=SUM(E5:E{row_num-1})",
        f"=SUM(F5:F{row_num-1})",
        f"=SUM(G5:G{row_num-1})",
    ])
    for col_idx in range(1, 8):
        cell = ws_sum.cell(row=row_num, column=col_idx)
        cell.font = Font(bold=True)
        if col_idx in (6, 7):
            cell.number_format = '#,##0'

    # Sheet 2: Detail Semua Voucher
    ws_det = wb.create_sheet(title="Detail Voucher")
    det_headers = ["No", "Kode Voucher", "Paket", "Durasi", "Harga (Rp)", "Status", "Keterangan", "Batch"]
    ws_det.append(det_headers)
    for col_idx in range(1, len(det_headers) + 1):
        cell = ws_det.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font

    for idx, r in enumerate(records, start=1):
        ws_det.append([
            idx, r['code'], r['paket'], r['durasi'], r['harga'],
            r['status_label'], 'Terjual' if r['is_sold'] else 'Stok Tersedia', r['batch']
        ])
        ws_det.cell(row=idx + 1, column=5).number_format = '#,##0'

    # Atur lebar kolom otomatis
    for sheet in (ws_sum, ws_det):
        for col in sheet.columns:
            max_len = max((len(str(cell.value or '')) for cell in col), default=10)
            sheet.column_dimensions[col[0].column_letter].width = min(max_len + 4, 32)

    response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = f'attachment; filename="Laporan_AdaWiFi{batch_suffix}_{timestamp}.xlsx"'
    wb.save(response)
    return response

@login_required
def delete_batch(request):
    if request.method == 'POST':
        target_batch = request.POST.get('batch_name', '')
        try:
            pool, api = get_api_connection()
            um_user = api.get_resource('/user-manager/user')
            deleted = 0
            for u in um_user.get():
                if (u.get('comment') or 'TANPA-BATCH') == target_batch:
                    um_user.remove(id=u.get('id'))
                    deleted += 1
            pool.disconnect()
            messages.success(request, f"Berhasil menghapus {deleted} voucher pada batch '{target_batch}'.")
        except Exception as e:
            messages.error(request, f"Gagal menghapus batch: {e}")
    return redirect('voucher_dashboard')

@login_required
def kick_active_user(request):
    if request.method == 'POST':
        active_id = request.POST.get('active_id', '')
        username = request.POST.get('username', '')
        try:
            pool, api = get_api_connection()
            api.get_resource('/ip/hotspot/active').remove(id=active_id)
            pool.disconnect()
            messages.success(request, f"Koneksi user '{username}' berhasil diputus.")
        except Exception as e:
            messages.error(request, f"Gagal memutus user: {e}")
    return redirect('voucher_dashboard')