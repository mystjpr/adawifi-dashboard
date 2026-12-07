import random
import re
import string
from django.conf import settings
import routeros_api
from .models import VoucherRecord


STATE_PRIORITY = {
    'running-active': 4,
    'running': 3,
    'used': 2,
    'expired': 2,
    'waiting': 1,
}


def is_simulation_mode():
    return getattr(settings, 'MIKROTIK_SIMULATION_MODE', True)


def get_api_connection(location):
    pool = routeros_api.RouterOsApiPool(
        host=location.host,
        username=location.username,
        password=location.password,
        port=location.port,
        plaintext_login=location.plaintext_login,
        use_ssl=location.use_ssl,
        ssl_verify=False,
        ssl_verify_hostname=False,
    )
    pool.socket_timeout = 6.0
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


def parse_ros_duration(dur_str):
    if not dur_str or dur_str in ('-', 'none', '0s'):
        return None if dur_str in ('', '-', 'none') else 0

    matches = re.findall(r'(\d+)([wdhms])', str(dur_str).lower())
    if matches:
        multipliers = {'w': 7 * 86400, 'd': 86400, 'h': 3600, 'm': 60, 's': 1}
        return sum(int(val) * multipliers[unit] for val, unit in matches)

    hms = re.match(r'^(\d+):(\d{2}):(\d{2})$', str(dur_str).strip())
    if hms:
        h, m, s = map(int, hms.groups())
        return h * 3600 + m * 60 + s

    return None


def normalize_ros_state(raw_state):
    cleaned = str(raw_state or 'waiting').strip().lower().replace(' ', '-')
    if cleaned == 'expired':
        return 'used'
    if cleaned in ('running-active', 'running', 'used', 'waiting'):
        return cleaned
    return 'waiting'


def create_vouchers_for_location(location, paket, qty, batch_tag, char_mode='alnum'):
    db_existing = set(
        VoucherRecord.objects.filter(location=location).values_list('code', flat=True)
    )

    if is_simulation_mode():
        created_codes = [
            generate_unique_code(paket.prefix, paket.code_length, db_existing, char_mode)
            for _ in range(qty)
        ]
        return created_codes, True

    pool, api = get_api_connection(location)
    try:
        um_user = api.get_resource('/user-manager/user')
        um_user_profile = api.get_resource('/user-manager/user-profile')
        router_existing = {u.get('name') for u in um_user.get()}
        existing_codes = db_existing.union(router_existing)

        created_codes = []
        for _ in range(qty):
            code = generate_unique_code(paket.prefix, paket.code_length, existing_codes, char_mode)
            um_user.add(name=code, comment=batch_tag)
            um_user_profile.add(user=code, profile=paket.name)
            created_codes.append(code)
        return created_codes, False
    finally:
        pool.disconnect()


def delete_batch_on_location(location, batch_tag):
    if is_simulation_mode():
        deleted_count, _ = VoucherRecord.objects.filter(
            location=location,
            batch_tag=batch_tag
        ).delete()
        return deleted_count

    pool, api = get_api_connection(location)
    try:
        um_user = api.get_resource('/user-manager/user')
        deleted = 0
        for u in um_user.get():
            if (u.get('comment') or 'TANPA-BATCH') == batch_tag:
                um_user.remove(id=u.get('id'))
                deleted += 1
        VoucherRecord.objects.filter(location=location, batch_tag=batch_tag).delete()
        return deleted
    finally:
        pool.disconnect()


def _build_simulated_active_users(location):
    recent = list(VoucherRecord.objects.filter(location=location)[:3])
    samples = [('12m30s', '2h47m30s', 10050), ('45m10s', '14m50s', 890), ('2h56m12s', '3m48s', 228)]
    active_users = []
    for idx, rec in enumerate(recent):
        up, left, left_sec = samples[idx % len(samples)]
        active_users.append({
            'id': f'sim-{rec.id}',
            'user': rec.code,
            'location_name': location.name,
            'paket': rec.paket_name,
            'badge': rec.badge,
            'address': f'10.50.{location.id}.{20 + idx}',
            'mac': f'AA:BB:CC:{location.id:02X}:20:{10 + idx:02X}',
            'uptime': up,
            'time_left': left,
            'time_left_seconds': left_sec,
        })
    return active_users


def sync_location_and_get_active(location, paket_by_name):
    if is_simulation_mode():
        return {
            'id': location.id,
            'name': location.name,
            'host': f"{location.host}:{location.port}",
            'online': True,
            'error': '',
            'sys_info': {'cpu': '7', 'uptime': '14d06:12:40', 'board': 'CHR (Simulasi)', 'version': 'v7.15'},
            'active_users': _build_simulated_active_users(location),
        }

    pool, api = get_api_connection(location)
    try:
        res = api.get_resource('/system/resource').get()
        sys_info = {
            'cpu': res[0].get('cpu-load', '0') if res else '0',
            'uptime': res[0].get('uptime', '-') if res else '-',
            'board': res[0].get('board-name', 'CHR') if res else 'CHR',
            'version': res[0].get('version', 'v7') if res else 'v7',
        }

        users_raw = api.get_resource('/user-manager/user').get()
        profiles_raw = api.get_resource('/user-manager/user-profile').get()

        profile_map = {}
        for p in profiles_raw:
            uname = p.get('user')
            if not uname:
                continue
            norm_state = normalize_ros_state(p.get('state', 'waiting'))
            curr_prio = STATE_PRIORITY.get(norm_state, 0)
            prev = profile_map.get(uname)
            if not prev or curr_prio >= STATE_PRIORITY.get(prev['state'], 0):
                profile_map[uname] = {
                    'profile': p.get('profile', '-'),
                    'state': norm_state,
                }

        existing_records = {
            rec.code: rec
            for rec in VoucherRecord.objects.filter(location=location)
        }

        to_update = []
        to_create = []

        for u in users_raw:
            uname = u.get('name', '')
            if not uname:
                continue
            ubatch = u.get('comment', 'TANPA-BATCH') or 'TANPA-BATCH'
            p_info = profile_map.get(uname, {'profile': '-', 'state': 'waiting'})
            pname = p_info['profile']
            pstate = p_info['state']

            rec = existing_records.get(uname)
            if rec:
                old_prio = STATE_PRIORITY.get(rec.last_state, 1)
                new_prio = STATE_PRIORITY.get(pstate, 1)
                if rec.last_state != pstate and (new_prio >= old_prio or rec.last_state in ('running-active', 'running')):
                    if not (rec.last_state != 'waiting' and pstate == 'waiting'):
                        rec.last_state = pstate
                        to_update.append(rec)
            else:
                p_obj = paket_by_name.get(pname)
                to_create.append(
                    VoucherRecord(
                        location=location,
                        paket=p_obj,
                        code=uname,
                        paket_name=pname,
                        durasi_label=p_obj.durasi_label if p_obj else '-',
                        badge=p_obj.badge if p_obj else 'secondary',
                        harga=p_obj.harga if p_obj else 0,
                        batch_tag=ubatch,
                        last_state=pstate,
                        is_simulated=False,
                    )
                )

        if to_update:
            VoucherRecord.objects.bulk_update(to_update, ['last_state'])
        if to_create:
            VoucherRecord.objects.bulk_create(to_create, ignore_conflicts=True)

        rec_lookup = {
            r.code: r
            for r in VoucherRecord.objects.filter(location=location).only('code', 'paket_name', 'badge')
        }

        active_users = []
        for act in api.get_resource('/ip/hotspot/active').get():
            uname = act.get('user', '-')
            rec = rec_lookup.get(uname)
            p_info = profile_map.get(uname, {})
            pname = rec.paket_name if rec else p_info.get('profile', '-')
            badge = rec.badge if rec else 'primary'
            time_left_raw = act.get('session-time-left', '') or '-'
            active_users.append({
                'id': act.get('id'),
                'user': uname,
                'location_name': location.name,
                'paket': pname,
                'badge': badge,
                'address': act.get('address', '-'),
                'mac': act.get('mac-address', '-'),
                'uptime': act.get('uptime', '-'),
                'time_left': time_left_raw,
                'time_left_seconds': parse_ros_duration(time_left_raw),
            })

        return {
            'id': location.id,
            'name': location.name,
            'host': f"{location.host}:{location.port}",
            'online': True,
            'error': '',
            'sys_info': sys_info,
            'active_users': active_users,
        }
    finally:
        pool.disconnect()


def fetch_active_users_only(location):
    if is_simulation_mode():
        return {
            'id': location.id,
            'name': location.name,
            'online': True,
            'sys_info': {'cpu': '7', 'uptime': '14d06:12:40'},
            'active_users': _build_simulated_active_users(location),
        }

    pool, api = get_api_connection(location)
    try:
        res = api.get_resource('/system/resource').get()
        sys_info = {
            'cpu': res[0].get('cpu-load', '0') if res else '0',
            'uptime': res[0].get('uptime', '-') if res else '-',
        }

        rec_lookup = {
            r.code: r
            for r in VoucherRecord.objects.filter(location=location).only('code', 'paket_name', 'badge')
        }

        active_users = []
        for act in api.get_resource('/ip/hotspot/active').get():
            uname = act.get('user', '-')
            rec = rec_lookup.get(uname)
            time_left_raw = act.get('session-time-left', '') or '-'
            active_users.append({
                'id': act.get('id'),
                'user': uname,
                'location_name': location.name,
                'paket': rec.paket_name if rec else '-',
                'badge': rec.badge if rec else 'primary',
                'address': act.get('address', '-'),
                'mac': act.get('mac-address', '-'),
                'uptime': act.get('uptime', '-'),
                'time_left': time_left_raw,
                'time_left_seconds': parse_ros_duration(time_left_raw),
            })

        return {
            'id': location.id,
            'name': location.name,
            'online': True,
            'sys_info': sys_info,
            'active_users': active_users,
        }
    finally:
        pool.disconnect()