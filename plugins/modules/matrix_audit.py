#!/usr/bin/python
# -*- coding: utf-8 -*-

from __future__ import absolute_import, division, print_function
__metaclass__ = type

DOCUMENTATION = r'''
---
module: matrix_audit
short_description: Compare a homeserver with its declared users and rooms (read-only)
description:
  - Reads users, rooms, room members and bot devices through the Synapse Admin API and compares
    them with the same declaration matrix_config converges to. Changes nothing.
  - Findings, each one line - a declared room that is missing; a declared member not joined or
    invited; a bot in a room it isn't declared in; a declared power level the room doesn't have; a room nobody declared that holds a bot, or no
    one at all; an active local user nobody declared; a bot with more devices than max_devices.
  - Rooms whose members are all declared humans (family rooms, direct chats) are counted as
    personal and are not findings.
  - Logs in once when admin_user is given and logs out at the end, so it leaves no device.
version_added: "2.1.0"
author: jackaltx
options:
  homeserver_url: {description: Homeserver base URL., type: str, required: true}
  access_token: {description: Admin access token. Or use admin_user + admin_password., type: str}
  admin_user: {description: Admin user ID to log in as., type: str}
  admin_password: {description: Admin password., type: str}
  domain: {description: Server name (the part after the colon)., type: str, required: true}
  humans: {description: Declared human user IDs (@a, a or @a:domain)., type: list, elements: str, default: []}
  bots: {description: Declared bot user IDs., type: list, elements: str, default: []}
  rooms:
    description: Declared rooms, the same shape as matrix_config rooms (alias + members).
    type: list
    elements: dict
    default: []
  provisioner:
    description: With access_token - the user matrix_config provisions as (its own level is left alone in classic rooms, so it isn't compared).
    type: str
  max_devices: {description: A bot with more devices than this is a finding., type: int, default: 2}
  login_wait_max:
    description: When the admin login is rate-limited (HTTP 429), wait what Synapse asks, up to this many seconds, and retry.
    type: int
    default: 360
  validate_certs: {description: Verify TLS., type: bool, default: true}
'''

EXAMPLES = r'''
- name: Weekly audit
  jackaltx.solti_matrix_mgr.matrix_audit:
    homeserver_url: "{{ matrix_homeserver_url }}"
    admin_user: "{{ matrix_admin_user }}"
    admin_password: "{{ matrix_admin_password }}"
    domain: "{{ matrix_domain }}"
    humans: "{{ matrix_humans | map(attribute='user_id') | list }}"
    bots: "{{ matrix_bots | map(attribute='user_id') | list }}"
    rooms: "{{ matrix_rooms }}"
  register: audit
'''

RETURN = r'''
ok: {description: True when there are no findings., type: bool, returned: always}
findings:
  description: One entry per problem - kind, subject, detail.
  type: list
  returned: always
summary:
  description: Counts - rooms_declared, rooms_ok, personal_rooms, users_active, bots, devices per bot.
  type: dict
  returned: always
'''

import json
import time

from ansible.module_utils.basic import AnsibleModule
from ansible.module_utils.urls import fetch_url

try:
    from urllib.parse import quote
except ImportError:  # pragma: no cover
    from urllib import quote


class Api(object):
    """Thin HTTP helper bound to one homeserver and token (same shape as matrix_config's)."""

    def __init__(self, module, homeserver_url, access_token=None):
        self.module = module
        self.base = homeserver_url.rstrip('/')
        self.token = access_token

    def call(self, method, path, body=None, token=True):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer %s" % self.token
        data = json.dumps(body) if body is not None else None
        resp, info = fetch_url(self.module, self.base + path, headers=headers, method=method, data=data)
        raw = resp.read() if resp else None
        if not raw:                     # on HTTP errors fetch_url has already read the body into info
            raw = info.get('body')
        try:
            payload = json.loads(raw) if raw else None
        except ValueError:
            payload = None
        return info['status'], payload

    def need(self, method, path, body=None, what=None):
        status, payload = self.call(method, path, body)
        if status != 200:
            self.module.fail_json(msg="%s failed: HTTP %s %s" % (what or path, status, payload))
        return payload


def q(value):
    return quote(value, safe='')


def full_id(user_id, domain):
    user_id = user_id if user_id.startswith('@') else '@' + user_id
    return user_id if ':' in user_id else '%s:%s' % (user_id, domain)


def local_users(api):
    users, token = [], None
    while True:
        path = "/_synapse/admin/v2/users?limit=500&guests=false&deactivated=false"
        if token:
            path += "&from=%s" % q(str(token))
        page = api.need("GET", path, what="List users")
        users += [u['name'] for u in page.get('users', [])]
        token = page.get('next_token')
        if not token:
            return users


def all_rooms(api):
    rooms, batch = [], None
    while True:
        path = "/_synapse/admin/v1/rooms?limit=500"
        if batch is not None:
            path += "&from=%s" % batch
        page = api.need("GET", path, what="List rooms")
        rooms += page.get('rooms', [])
        batch = page.get('next_batch')
        if batch is None:
            return rooms


# Room versions where the creator is an ordinary power-levels user (same as matrix_config).
CLASSIC_ROOM_VERSIONS = {str(v) for v in range(1, 12)}


def room_state(api, room_id):
    return api.need("GET", "/_synapse/admin/v1/rooms/%s/state" % q(room_id), what="Room state").get('state', [])


def state_content(state, ev_type):
    for ev in state:
        if ev.get('type') == ev_type and ev.get('state_key', '') == '':
            return ev
    return None


def present_members(state):
    """Users joined or invited, from room state (an invite counts, as in matrix_config)."""
    return set(ev['state_key'] for ev in state
               if ev.get('type') == 'm.room.member'
               and ev.get('content', {}).get('membership') in ('join', 'invite'))


def power_level_gaps(state, members, domain, admin_user):
    """Declared power levels the room doesn't have: [(user, declared, actual)]. Skips what
    matrix_config skips: privileged creators (room v12+), else the provisioning admin."""
    create = state_content(state, 'm.room.create') or {}
    content = create.get('content', {})
    if str(content.get('room_version', '1')) in CLASSIC_ROOM_VERSIONS:
        skip = {admin_user} if admin_user else set()
    else:
        skip = {create.get('sender')} | set(content.get('additional_creators', []))
    pl = (state_content(state, 'm.room.power_levels') or {}).get('content', {})
    users, default = pl.get('users', {}), pl.get('users_default', 0)
    gaps = []
    for m in members:
        if 'power_level' not in m:
            continue
        uid = full_id(m['user_id'], domain)
        if uid in skip:
            continue
        actual = users.get(uid, default)
        if actual != m['power_level']:
            gaps.append((uid, m['power_level'], actual))
    return gaps


def audit(api, p):
    domain = p['domain']
    admin_user = full_id(p['admin_user'], domain) if p.get('admin_user') else p.get('provisioner')
    humans = set(full_id(u, domain) for u in p['humans'])
    bots = set(full_id(u, domain) for u in p['bots'])
    findings = []

    def find(kind, subject, detail):
        findings.append({"kind": kind, "subject": subject, "detail": detail})

    rooms = all_rooms(api)
    declared_ids = set()
    rooms_ok = 0
    for room in p['rooms']:
        alias = room.get('alias') or room.get('name')
        full_alias = alias if alias.startswith('#') else '#%s:%s' % (alias, domain)
        status, payload = api.call("GET", "/_matrix/client/v3/directory/room/%s" % q(full_alias))
        if status != 200 or not payload or not payload.get('room_id'):
            find("room_missing", full_alias, "declared, not on the server")
            continue
        room_id = payload['room_id']
        declared_ids.add(room_id)
        state = room_state(api, room_id)
        present = present_members(state)
        wanted = set(full_id(m['user_id'], domain) for m in room.get('members', []))
        problems = 0
        for user in sorted(wanted - present):
            find("member_missing", full_alias, "%s is declared but not joined or invited" % user)
            problems += 1
        for user in sorted((present - wanted) & bots):
            find("bot_not_declared_here", full_alias, "%s is in the room but not declared for it" % user)
            problems += 1
        for user, declared, actual in power_level_gaps(state, room.get('members', []), domain, admin_user):
            find("power_level", full_alias, "%s has power level %s, declared %s" % (user, actual, declared))
            problems += 1
        rooms_ok += 0 if problems else 1

    personal = 0
    for room in rooms:
        room_id = room['room_id']
        if room_id in declared_ids:
            continue
        label = room.get('canonical_alias') or room.get('name') or room_id
        present = present_members(room_state(api, room_id))
        local = set(u for u in present if u.endswith(':' + domain))
        if not present:
            find("room_empty", label, "no members; nothing declares it")
        elif local and local <= humans:
            personal += 1
        else:
            others = sorted(local - humans)
            find("room_undeclared", label, "not declared; members include %s" % ", ".join(others or sorted(present)))

    active = local_users(api)
    for user in sorted(set(active) - humans - bots):
        find("user_undeclared", user, "active local user that nobody declared")

    devices = {}
    for bot in sorted(bots):
        status, payload = api.call("GET", "/_synapse/admin/v2/users/%s/devices" % q(bot))
        if status == 404:
            find("bot_missing", bot, "declared bot has no account")
            continue
        if status != 200:
            api.module.fail_json(msg="Devices of %s: HTTP %s %s" % (bot, status, payload))
        n = payload.get('total', len(payload.get('devices', [])))
        devices[bot] = n
        if n > p['max_devices']:
            find("bot_devices", bot, "%d devices (max %d) — old logins left behind" % (n, p['max_devices']))

    summary = {
        "rooms_declared": len(p['rooms']),
        "rooms_ok": rooms_ok,
        "rooms_on_server": len(rooms),
        "personal_rooms": personal,
        "users_active": len(active),
        "bots": len(bots),
        "devices": devices,
    }
    return findings, summary


def main():
    module = AnsibleModule(
        argument_spec=dict(
            homeserver_url=dict(type='str', required=True),
            access_token=dict(type='str', no_log=True),
            admin_user=dict(type='str'),
            admin_password=dict(type='str', no_log=True),
            domain=dict(type='str', required=True),
            humans=dict(type='list', elements='str', default=[]),
            bots=dict(type='list', elements='str', default=[]),
            rooms=dict(type='list', elements='dict', default=[]),
            provisioner=dict(type='str'),
            max_devices=dict(type='int', default=2),
            login_wait_max=dict(type='int', default=360),
            validate_certs=dict(type='bool', default=True),
        ),
        supports_check_mode=True,
        required_one_of=[('access_token', 'admin_user')],
        mutually_exclusive=[('access_token', 'admin_user')],
        required_together=[('admin_user', 'admin_password')],
    )
    p = module.params
    api = Api(module, p['homeserver_url'], p['access_token'])

    logged_in = False
    if p['admin_user']:
        for attempt in range(3):
            status, body = api.call("POST", "/_matrix/client/v3/login", {
                "type": "m.login.password",
                "identifier": {"type": "m.id.user", "user": full_id(p['admin_user'], p['domain'])},
                "password": p['admin_password'],
                "initial_device_display_name": "matrix_audit",
            }, token=False)
            wait_ms = (body or {}).get('retry_after_ms', 0) if status == 429 else 0
            if status != 429 or attempt == 2 or wait_ms > p['login_wait_max'] * 1000:
                break
            time.sleep(wait_ms / 1000.0 + 1)      # Synapse's per-account login limit (~1 per 5.5 min)
        if status != 200 or not body or not body.get('access_token'):
            module.fail_json(msg="Admin login failed: HTTP %s" % status)
        api.token = body['access_token']
        logged_in = True
    try:
        findings, summary = audit(api, p)
    finally:
        if logged_in:
            api.call("POST", "/_matrix/client/v3/logout", {})

    module.exit_json(changed=False, ok=not findings, findings=findings, summary=summary)


if __name__ == '__main__':
    main()
