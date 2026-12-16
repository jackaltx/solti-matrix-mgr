#!/usr/bin/python
# -*- coding: utf-8 -*-

"""
Ansible module for declarative Matrix configuration management.
"""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

DOCUMENTATION = r'''
---
module: matrix_config
short_description: Declarative Matrix configuration (users + rooms)
version_added: "0.2.0"
description:
    - Manage Matrix users and rooms declaratively on a Synapse homeserver
    - Query first, create/update only what's needed (idempotent; a rerun reports changed=false)
    - Never deletes resources (additive only)
    - Verifies only resources in the provided config
    - Supports check mode (reads only; reports what would change)
options:
    homeserver_url:
        description: URL of the Matrix homeserver
        required: true
        type: str
    access_token:
        description:
            - Admin access token. Give this, or C(admin_user) + C(admin_password).
        type: str
        no_log: true
    admin_user:
        description:
            - Admin localpart or full user ID. With C(admin_password), the module logs in
              once and logs out at the end (no token or device left behind).
            - Each call is one admin login. Synapse limits logins per account
              (C(rc_login.account), default burst 3); a playbook that calls this module
              several times should log in once and pass C(access_token) instead.
        type: str
    admin_password:
        description: Password for C(admin_user)
        type: str
        no_log: true
    domain:
        description: Matrix domain (e.g., example.com); appended to IDs given without one
        required: true
        type: str
    generate_tokens:
        description:
            - Which users with a password get an access token in the C(tokens) result
              (each token is a password login, i.e. a new device).
            - C(created) — only users created by this run (default).
            - C(always) — every user with a password, every run (the pre-1.1 behaviour;
              creates a device per user per run and can hit Synapse's login rate limit).
            - C(never) — no logins.
        type: str
        choices: [created, always, never]
        default: created
    users:
        description: List of users to ensure exist
        type: list
        elements: dict
        default: []
        suboptions:
            user_id:
                description: Localpart ("@alice" or "alice") or full ID ("@alice:example.com"); must be local
                required: true
                type: str
            displayname:
                description: Display name
                type: str
            password:
                description: Password (only used on creation)
                type: str
                no_log: true
            admin:
                description: Admin privileges
                type: bool
                default: false
            user_type:
                description: Synapse user type (e.g. C(bot))
                type: str
            ratelimit_override:
                description: Rate limit override (C(messages_per_second), C(burst_count)); reconciled every run
                type: dict
    rooms:
        description: List of rooms to ensure exist
        type: list
        elements: dict
        default: []
        suboptions:
            alias:
                description: Room alias without # or domain
                required: true
                type: str
            name:
                description: Room name
                type: str
            topic:
                description: Room topic
                type: str
            encrypted:
                description: Enable encryption
                type: bool
                default: false
            members:
                description:
                    - Room members (dicts with C(user_id) and optional C(power_level)).
                    - Local users are force-joined via the Synapse admin API; users on other
                      servers get an invite (counted as present once invited).
                    - Room creators are skipped for power levels on room versions where they
                      already hold full power (v12+).
                type: list
                elements: dict
            retention:
                description: Message retention policy (auto-delete old messages); applied on creation
                type: dict
                suboptions:
                    max_lifetime_days:
                        description: Delete messages after N days
                        type: int
                    min_lifetime_days:
                        description: Keep messages at least N days
                        type: int
    default_members:
        description: >
            Members automatically added to every room (e.g. admin accounts, operators).
            Merged with each room's own members list; per-room entries win on conflict.
            The token owner is never re-invited (they auto-join as creator) but their
            power level is still applied where the room version allows it.
        type: list
        elements: dict
        default: []
        suboptions:
            user_id:
                description: User ID with or without leading @
                required: true
                type: str
            power_level:
                description: Power level to assign
                type: int
    validate_certs:
        description: Validate SSL certificates
        type: bool
        default: true
author:
    - Claude & Jackal
'''

EXAMPLES = r'''
- name: Apply Matrix configuration (module logs in and out itself)
  jackaltx.solti_matrix_mgr.matrix_config:
    homeserver_url: "http://127.0.0.1:8008"
    admin_user: admin
    admin_password: "{{ admin_pass }}"
    domain: "example.com"
    users:
      - user_id: "@alice"
        displayname: "Alice"
        password: "{{ alice_pass }}"
      - user_id: "@bot"
        displayname: "Bot"
        password: "{{ bot_pass }}"
        user_type: bot
        ratelimit_override: { messages_per_second: 0, burst_count: 0 }
    rooms:
      - alias: "team"
        name: "Team Chat"
        members:
          - user_id: "@admin"
            power_level: 100
          - user_id: "@alice"
            power_level: 100
          - user_id: "@bob:other.example.org"   # remote: invited
  register: result

- debug:
    msg: "{{ result.summary }}"
'''

RETURN = r'''
changed:
    description: Whether any changes were made
    type: bool
    returned: always
users:
    description: User operation results
    type: list
    returned: always
    elements: dict
    sample:
        - user: "@admin:example.com"
          action: created
        - user: "@alice:example.com"
          action: unchanged
rooms:
    description: Room operation results
    type: list
    returned: always
    elements: dict
    sample:
        - alias: "#team:example.com"
          action: created
          members_invited: ["@alice"]
tokens:
    description: Access tokens by full user ID (see C(generate_tokens))
    type: dict
    returned: always
summary:
    description: Summary of changes
    type: dict
    returned: always
    sample:
        users_created: 1
        users_updated: 0
        users_unchanged: 1
        rooms_created: 1
        rooms_unchanged: 0
'''

import json
from ansible.module_utils.basic import AnsibleModule
from ansible.module_utils.urls import fetch_url
try:
    from urllib.parse import quote
except ImportError:
    from urllib import quote

# Room versions where the creator is an ordinary power-levels user. Anything else
# (v12+, MSC4289 "privileged creators") gives creators infinite power and rejects
# them in m.room.power_levels content.users.
CLASSIC_ROOM_VERSIONS = {str(v) for v in range(1, 12)}


class Api(object):
    """Thin HTTP helper bound to one homeserver and token."""

    def __init__(self, module, homeserver_url, access_token=None):
        self.module = module
        self.base = homeserver_url.rstrip('/')
        self.token = access_token

    def call(self, method, path, body=None, token=True):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer %s" % self.token
        data = json.dumps(body) if body is not None else None
        resp, info = fetch_url(self.module, self.base + path, headers=headers,
                               method=method, data=data)
        payload = None
        raw = resp.read() if resp else info.get('body')
        if raw:
            try:
                payload = json.loads(raw)
            except ValueError:
                payload = None
        return info['status'], payload

    def need(self, method, path, body=None, ok=(200,), what=None):
        """Call and fail the module unless the status is in ok."""
        status, payload = self.call(method, path, body)
        if status not in ok:
            self.module.fail_json(msg="%s failed: HTTP %s %s" % (
                what or "%s %s" % (method, path), status, payload))
        return payload


def q(value):
    return quote(value, safe='')


def full_id(user_id, domain):
    """'@alice' / 'alice' / '@alice:example.com' -> '@alice:example.com'"""
    if not user_id.startswith('@'):
        user_id = '@' + user_id
    if ':' not in user_id:
        user_id = '%s:%s' % (user_id, domain)
    return user_id


def short_id(user_id):
    return user_id.split(':')[0]


# --- users -----------------------------------------------------------------

def query_user(api, user_id):
    status, payload = api.call("GET", "/_synapse/admin/v2/users/%s" % q(user_id))
    if status == 200:
        return payload
    if status == 404:
        return None
    api.module.fail_json(msg="Failed to query user %s: HTTP %s %s" % (user_id, status, payload))


def ensure_ratelimit(api, user_id, ratelimit):
    """Set the override if it differs. Returns True if changed (or would change)."""
    current = api.need("GET", "/_synapse/admin/v1/users/%s/override_ratelimit" % q(user_id),
                       what="Read ratelimit of %s" % user_id) or {}
    desired = {
        "messages_per_second": ratelimit.get('messages_per_second', 0),
        "burst_count": ratelimit.get('burst_count', 0),
    }
    if all(current.get(k) == v for k, v in desired.items()):
        return False
    if not api.module.check_mode:
        api.need("POST", "/_synapse/admin/v1/users/%s/override_ratelimit" % q(user_id), desired,
                 what="Set ratelimit of %s" % user_id)
    return True


def ensure_user(api, domain, user_config):
    """Ensure user exists and matches config."""
    user_id = full_id(user_config['user_id'], domain)
    if not user_id.endswith(':' + domain):
        api.module.fail_json(msg="users: %s is not on %s (only local users can be managed)" % (user_id, domain))

    current = query_user(api, user_id)

    if current is None:
        body = {
            "displayname": user_config.get('displayname', ''),
            "admin": user_config.get('admin', False),
        }
        if user_config.get('password'):
            body['password'] = user_config['password']
        if user_config.get('user_type'):
            body['user_type'] = user_config['user_type']
        if not api.module.check_mode:
            api.need("PUT", "/_synapse/admin/v2/users/%s" % q(user_id), body, ok=(200, 201),
                     what="Create user %s" % user_id)
            if user_config.get('ratelimit_override'):
                ensure_ratelimit(api, user_id, user_config['ratelimit_override'])
        return {'user': user_id, 'action': 'created', 'changed': True}

    body = {}
    if user_config.get('displayname') and user_config['displayname'] != current.get('displayname'):
        body['displayname'] = user_config['displayname']
    if bool(user_config.get('admin', False)) != bool(current.get('admin', False)):
        body['admin'] = bool(user_config.get('admin', False))
    if user_config.get('user_type') and user_config['user_type'] != current.get('user_type'):
        body['user_type'] = user_config['user_type']
    changed_fields = list(body.keys())

    if body and not api.module.check_mode:
        api.need("PUT", "/_synapse/admin/v2/users/%s" % q(user_id), body, ok=(200, 201),
                 what="Update user %s" % user_id)

    if user_config.get('ratelimit_override') and \
            ensure_ratelimit(api, user_id, user_config['ratelimit_override']):
        changed_fields.append('ratelimit_override')

    if changed_fields:
        return {'user': user_id, 'action': 'updated', 'fields': changed_fields, 'changed': True}
    return {'user': user_id, 'action': 'unchanged', 'changed': False}


def password_login(api, user_id, password):
    """Return an access token, or None if the login fails."""
    status, payload = api.call("POST", "/_matrix/client/v3/login", {
        "type": "m.login.password",
        "identifier": {"type": "m.id.user", "user": user_id},
        "password": password,
    }, token=False)
    if status == 200 and payload:
        return payload.get('access_token')
    return None


# --- rooms -----------------------------------------------------------------

def query_room(api, room_alias):
    status, payload = api.call("GET", "/_matrix/client/v3/directory/room/%s" % q(room_alias))
    if status == 200:
        return payload.get('room_id')
    if status == 404:
        return None
    api.module.fail_json(msg="Failed to resolve %s: HTTP %s %s" % (room_alias, status, payload))


def create_room(api, room_config):
    alias_short = room_config['alias'].lstrip('#')
    body = {
        "room_alias_name": alias_short,
        "name": room_config.get('name', alias_short),
        "preset": "private_chat",
        "visibility": "private",
        # State changes require level 100 (bureaucrats only); anyone can send messages.
        "power_level_content_override": {
            'state_default': room_config.get('state_default', 100),
            'events_default': 0,
        },
    }
    if room_config.get('topic'):
        body['topic'] = room_config['topic']
    if room_config.get('encrypted', False):
        body['initial_state'] = [{
            "type": "m.room.encryption",
            "state_key": "",
            "content": {"algorithm": "m.megolm.v1.aes-sha2"},
        }]
    payload = api.need("POST", "/_matrix/client/v3/createRoom", body, ok=(200,),
                       what="Create room #%s" % alias_short)
    return payload['room_id']


def room_state(api, room_id):
    """Full room state via the admin API (works whether or not the caller is in the room)."""
    payload = api.need("GET", "/_synapse/admin/v1/rooms/%s/state" % q(room_id),
                       what="Read state of %s" % room_id)
    return payload.get('state', [])


def state_event(state, event_type, state_key=''):
    for ev in state:
        if ev.get('type') == event_type and ev.get('state_key', '') == state_key:
            return ev
    return None


def present_members(state):
    """Users joined or invited, from room state."""
    return {
        ev['state_key'] for ev in state
        if ev.get('type') == 'm.room.member'
        and ev.get('content', {}).get('membership') in ('join', 'invite')
    }


def privileged_creators(state):
    """Creators that must not appear in power_levels.users (room v12+); else empty."""
    create = state_event(state, 'm.room.create')
    if not create:
        return set()
    content = create.get('content', {})
    if str(content.get('room_version', '1')) in CLASSIC_ROOM_VERSIONS:
        return set()
    return {create.get('sender')} | set(content.get('additional_creators', []))


def add_member(api, room_id, user_id, domain):
    """Local user: admin force-join (Synapse invites first for invite-only rooms).
    Remote user: client invite from the caller. Returns 'joined' or 'invited'."""
    if api.module.check_mode:
        return 'joined' if user_id.endswith(':' + domain) else 'invited'
    if user_id.endswith(':' + domain):
        api.need("POST", "/_synapse/admin/v1/join/%s" % q(room_id), {"user_id": user_id},
                 what="Join %s to %s" % (user_id, room_id))
        return 'joined'
    api.need("POST", "/_matrix/client/v3/rooms/%s/invite" % q(room_id), {"user_id": user_id},
             what="Invite %s to %s" % (user_id, room_id))
    return 'invited'


def ensure_power_levels(api, room_id, state, members, domain, caller_user_id):
    """Merge declared power levels into m.room.power_levels. Returns True if changed."""
    skip = privileged_creators(state)
    if caller_user_id and not skip:
        # Classic rooms: leave the caller's own level alone (pre-1.1 behaviour)
        skip = {caller_user_id}

    desired = {}
    for member in members:
        if 'power_level' not in member:
            continue
        uid = full_id(member['user_id'], domain)
        if uid in skip:
            continue
        desired[uid] = member['power_level']
    if not desired:
        return False

    current_ev = state_event(state, 'm.room.power_levels')
    if current_ev is None:
        api.module.fail_json(msg="Room %s has no m.room.power_levels event" % room_id)
    current = current_ev.get('content', {})
    current_users = current.get('users', {})

    if all(current_users.get(uid) == level for uid, level in desired.items()):
        return False

    if not api.module.check_mode:
        new_state = dict(current)
        new_state['users'] = dict(current_users, **desired)
        api.need("PUT", "/_matrix/client/v3/rooms/%s/state/m.room.power_levels" % q(room_id),
                 new_state, what="Set power levels in %s" % room_id)
    return True


def set_retention_policy(api, room_id, retention):
    content = {}
    if 'max_lifetime_days' in (retention or {}):
        content['max_lifetime'] = retention['max_lifetime_days'] * 86400000
    if 'min_lifetime_days' in (retention or {}):
        content['min_lifetime'] = retention['min_lifetime_days'] * 86400000
    if not content:
        return False
    if not api.module.check_mode:
        api.need("PUT", "/_matrix/client/v3/rooms/%s/state/m.room.retention" % q(room_id),
                 content, what="Set retention in %s" % room_id)
    return True


def ensure_room(api, domain, room_config, caller_user_id):
    room_alias = "#%s:%s" % (room_config['alias'].lstrip('#'), domain)
    desired_members = []
    for member in room_config.get('members', []):
        uid = full_id(member['user_id'], domain)
        if uid not in desired_members:
            desired_members.append(uid)

    room_id = query_room(api, room_alias)

    if room_id is None:
        if api.module.check_mode:
            return {'alias': room_alias, 'action': 'created', 'changed': True,
                    'members_invited': [short_id(u) for u in desired_members]}
        room_id = create_room(api, room_config)
        retention_set = set_retention_policy(api, room_id, room_config.get('retention'))
        members_invited = []
        for uid in desired_members:
            if uid != caller_user_id:           # the creator is already joined
                add_member(api, room_id, uid, domain)
            members_invited.append(short_id(uid))
        # Power levels after joins, from fresh state
        state = room_state(api, room_id)
        power_levels_set = ensure_power_levels(api, room_id, state, room_config.get('members', []),
                                               domain, caller_user_id)
        result = {'alias': room_alias, 'room_id': room_id, 'action': 'created',
                  'members_invited': members_invited, 'changed': True}
        if retention_set:
            result['retention_set'] = True
        if power_levels_set:
            result['power_levels_set'] = True
        return result

    state = room_state(api, room_id)
    current_members = present_members(state)
    missing = [uid for uid in desired_members if uid not in current_members]

    members_added = []
    for uid in missing:
        add_member(api, room_id, uid, domain)
        members_added.append(short_id(uid))

    if members_added and not api.module.check_mode:
        state = room_state(api, room_id)
    power_levels_changed = ensure_power_levels(api, room_id, state, room_config.get('members', []),
                                               domain, caller_user_id)

    debug_info = {
        'current_members': sorted(current_members),
        'desired_members': desired_members,
        'missing_members': missing,
    }
    if members_added or power_levels_changed:
        result = {'alias': room_alias, 'room_id': room_id, 'action': 'updated',
                  'debug': debug_info, 'changed': True}
        if members_added:
            result['members_added'] = members_added
        if power_levels_changed:
            result['power_levels_set'] = True
        return result

    return {'alias': room_alias, 'room_id': room_id, 'action': 'unchanged',
            'debug': debug_info, 'changed': False}


def merge_members(default_members, room_members, domain):
    """default_members + room members, keyed by full user ID; room entries win."""
    merged = {}
    for m in list(default_members) + list(room_members or []):
        merged[full_id(m['user_id'], domain)] = m
    return list(merged.values())


# --- main ------------------------------------------------------------------

def run_module():
    module_args = dict(
        homeserver_url=dict(type='str', required=True),
        access_token=dict(type='str', no_log=True),
        admin_user=dict(type='str'),
        admin_password=dict(type='str', no_log=True),
        domain=dict(type='str', required=True),
        generate_tokens=dict(type='str', default='created', choices=['created', 'always', 'never']),
        users=dict(type='list', elements='dict', default=[]),
        rooms=dict(type='list', elements='dict', default=[]),
        default_members=dict(type='list', elements='dict', default=[]),
        validate_certs=dict(type='bool', default=True),
    )

    module = AnsibleModule(
        argument_spec=module_args,
        supports_check_mode=True,
        required_one_of=[('access_token', 'admin_user')],
        mutually_exclusive=[('access_token', 'admin_user')],
        required_together=[('admin_user', 'admin_password')],
    )

    p = module.params
    domain = p['domain']
    api = Api(module, p['homeserver_url'], p['access_token'])

    logged_in = False
    if p['admin_user']:
        api.token = password_login(api, full_id(p['admin_user'], domain), p['admin_password'])
        if not api.token:
            module.fail_json(msg="Admin login failed for %s" % full_id(p['admin_user'], domain))
        logged_in = True

    try:
        result = apply_config(api, domain, p)
    finally:
        if logged_in:
            api.call("POST", "/_matrix/client/v3/logout", {})

    module.exit_json(**result)


def apply_config(api, domain, p):
    user_results = []
    room_results = []
    user_tokens = {}

    for user_config in p['users']:
        result = ensure_user(api, domain, user_config)
        user_results.append(result)

        want_token = (
            user_config.get('password')
            and not api.module.check_mode
            and (p['generate_tokens'] == 'always'
                 or (p['generate_tokens'] == 'created' and result['action'] == 'created'))
        )
        if want_token:
            token = password_login(api, result['user'], user_config['password'])
            if token:
                user_tokens[result['user']] = token

    status, whoami = api.call("GET", "/_matrix/client/v3/account/whoami")
    caller_user_id = whoami.get('user_id') if status == 200 and whoami else None

    for room_config in p['rooms']:
        effective = dict(room_config)
        effective['members'] = merge_members(p['default_members'], room_config.get('members'), domain)
        room_results.append(ensure_room(api, domain, effective, caller_user_id))

    def count(results, action):
        return len([r for r in results if r['action'] == action])

    summary = {
        'users_created': count(user_results, 'created'),
        'users_updated': count(user_results, 'updated'),
        'users_unchanged': count(user_results, 'unchanged'),
        'rooms_created': count(room_results, 'created'),
        'rooms_updated': count(room_results, 'updated'),
        'rooms_members_added': count(room_results, 'updated'),  # compat alias
        'rooms_unchanged': count(room_results, 'unchanged'),
    }

    return dict(
        changed=any(r['changed'] for r in user_results + room_results),
        users=user_results,
        rooms=room_results,
        summary=summary,
        tokens=user_tokens,
    )


def main():
    run_module()


if __name__ == '__main__':
    main()
