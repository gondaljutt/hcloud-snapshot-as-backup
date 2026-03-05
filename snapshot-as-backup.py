# Licensed under MIT (https://github.com/fbrettnich/hcloud-snapshot-as-backup/blob/main/LICENSE)

import os
import sys
import json
import time
import requests
from cron_validator import CronScheduler

base_url = "https://api.hetzner.cloud/v1"
api_token = ""
snapshot_name = ""
label_selector = ""
keep_last_default = 3
request_timeout = 30
headers = {}
servers = {}
servers_keep_last = {}
snapshot_list = {}
exit_code = 0

# Run-level counters; reset at the start of each run()
_snapshots_created = 0
_snapshots_deleted = 0
_errors = 0


def get_servers(page=1):
    global exit_code, _errors
    url = base_url + f"/servers?label_selector={label_selector}=true&page=" + str(page)

    try:
        r = requests.get(url=url, headers=headers, timeout=request_timeout)
    except requests.exceptions.Timeout:
        print(f"Servers Page #{page}: request timed out after {request_timeout}s")
        exit_code = 1
        _errors += 1
        return
    except requests.exceptions.ConnectionError as e:
        print(f"Servers Page #{page}: connection error: {e}")
        exit_code = 1
        _errors += 1
        return

    if not r.ok:
        print(f"Servers Page #{page} could not be retrieved: {r.reason}")
        print(r.text)
        exit_code = 1
        _errors += 1

    else:
        r = r.json()
        np = r['meta']['pagination']['next_page']

        for s in r['servers']:
            servers[s['id']] = s

            keep_last = keep_last_default
            label_key = f"{label_selector}.KEEP-LAST"
            if label_key in s['labels']:
                try:
                    keep_last = int(s['labels'][label_key])
                except ValueError:
                    print(
                        f"Server #{s['id']}: invalid {label_key} label value "
                        f"'{s['labels'][label_key]}', using default ({keep_last_default})"
                    )

            if keep_last < 1:
                keep_last = 1

            servers_keep_last[s['id']] = keep_last

        if np is not None:
            get_servers(np)


def create_snapshot(server_id, snapshot_desc):
    global exit_code, _snapshots_created, _errors
    url = base_url + "/servers/" + str(server_id) + "/actions/create_image"

    try:
        r = requests.post(
            url=url,
            json={"description": snapshot_desc, "type": "snapshot", "labels": {f"{label_selector}": ""}},
            headers=headers,
            timeout=request_timeout
        )
    except requests.exceptions.Timeout:
        print(f"Snapshot for Server #{server_id}: request timed out after {request_timeout}s")
        exit_code = 1
        _errors += 1
        return
    except requests.exceptions.ConnectionError as e:
        print(f"Snapshot for Server #{server_id}: connection error: {e}")
        exit_code = 1
        _errors += 1
        return

    if not r.ok:
        print(f"Snapshot for Server #{server_id} could not be created: {r.reason}")
        print(r.text)
        exit_code = 1
        _errors += 1
    else:
        image_id = r.json()['image']['id']
        print(f"Snapshot #{image_id} (Server #{server_id}) has been created")
        _snapshots_created += 1


def get_snapshots(page=1):
    global exit_code, _errors
    url = base_url + f"/images?type=snapshot&label_selector={label_selector}&page=" + str(page)

    try:
        r = requests.get(url=url, headers=headers, timeout=request_timeout)
    except requests.exceptions.Timeout:
        print(f"Snapshots Page #{page}: request timed out after {request_timeout}s")
        exit_code = 1
        _errors += 1
        return
    except requests.exceptions.ConnectionError as e:
        print(f"Snapshots Page #{page}: connection error: {e}")
        exit_code = 1
        _errors += 1
        return

    if not r.ok:
        print(f"Snapshots Page #{page} could not be retrieved: {r.reason}")
        print(r.text)
        exit_code = 1
        _errors += 1

    else:
        r = r.json()
        np = r['meta']['pagination']['next_page']

        for i in r['images']:
            if i['created_from']['id'] in snapshot_list:
                snapshot_list[i['created_from']['id']].append(i['id'])
            else:
                snapshot_list[i['created_from']['id']] = [i['id']]

        if np is not None:
            get_snapshots(np)


def cleanup_snapshots():
    for k in snapshot_list:
        si = snapshot_list[k]
        keep_last = keep_last_default

        if k in servers_keep_last:
            keep_last = servers_keep_last[k]

        if len(si) > keep_last:
            si.sort(reverse=True)
            si = si[keep_last:]

            for s in si:
                delete_snapshots(snapshot_id=s, server_id=k)


def delete_snapshots(snapshot_id, server_id):
    global exit_code, _snapshots_deleted, _errors
    url = base_url + "/images/" + str(snapshot_id)

    try:
        r = requests.delete(url=url, headers=headers, timeout=request_timeout)
    except requests.exceptions.Timeout:
        print(f"Snapshot #{snapshot_id} (Server #{server_id}): delete request timed out after {request_timeout}s")
        exit_code = 1
        _errors += 1
        return
    except requests.exceptions.ConnectionError as e:
        print(f"Snapshot #{snapshot_id} (Server #{server_id}): connection error: {e}")
        exit_code = 1
        _errors += 1
        return

    if not r.ok:
        print(f"Snapshot #{snapshot_id} (Server #{server_id}) could not be deleted: {r.reason}")
        print(r.text)
        exit_code = 1
        _errors += 1
    else:
        print(f"Snapshot #{snapshot_id} (Server #{server_id}) was successfully deleted")
        _snapshots_deleted += 1


def run():
    global exit_code, _snapshots_created, _snapshots_deleted, _errors

    if not api_token or not api_token.strip():
        print("API token is missing or empty. Set the API_TOKEN environment variable or configure it in config.json.")
        sys.exit(1)

    exit_code = 0
    _snapshots_created = 0
    _snapshots_deleted = 0
    _errors = 0

    servers.clear()
    servers_keep_last.clear()
    snapshot_list.clear()
    headers['Content-Type'] = "application/json"
    headers['Authorization'] = "Bearer " + api_token.strip()

    get_servers()

    if not servers:
        print("No servers found with label")

    for server in servers:
        create_snapshot(
            server_id=server,
            snapshot_desc=str(snapshot_name)
            .replace("%id%", str(server))
            .replace("%name%", servers[server]['name'])
            .replace("%timestamp%", str(int(time.time())))
            .replace("%date%", str(time.strftime("%Y-%m-%d")))
            .replace("%time%", str(time.strftime("%H:%M:%S")))
        )

    get_snapshots()

    if not snapshot_list:
        print("No snapshots found with label")

    cleanup_snapshots()

    print(
        f"\nRun complete: {_snapshots_created} snapshot(s) created, "
        f"{_snapshots_deleted} deleted, {_errors} error(s)"
    )


if __name__ == '__main__':

    IN_DOCKER_CONTAINER = os.environ.get('IN_DOCKER_CONTAINER', False)

    if IN_DOCKER_CONTAINER:
        api_token = os.environ.get('API_TOKEN')
        snapshot_name = os.environ.get('SNAPSHOT_NAME', "%name%-%timestamp%")
        label_selector = os.environ.get('LABEL_SELECTOR', 'AUTOBACKUP')

        try:
            keep_last_default = int(os.environ.get('KEEP_LAST', 3))
        except ValueError:
            print(
                f"Invalid KEEP_LAST value '{os.environ.get('KEEP_LAST')}': "
                f"must be a positive integer. Defaulting to 3."
            )
            keep_last_default = 3

        try:
            request_timeout = int(os.environ.get('REQUEST_TIMEOUT', 30))
        except ValueError:
            request_timeout = 30

        cron_string = os.environ.get('CRON', '0 1 * * *')

        if cron_string is False or cron_string.lower() == 'false':
            run()
            sys.exit(exit_code)

        else:
            print(f"Starting CronScheduler [{cron_string}]...")
            cron_scheduler = CronScheduler(cron_string)

            while True:
                try:
                    if cron_scheduler.time_for_execution():
                        print("Script is now executed by cron...")
                        run()
                except KeyboardInterrupt:
                    sys.exit(0)

                time.sleep(1)

    else:
        config_path = os.path.join(os.path.abspath(os.path.dirname(__file__)), "config.json")

        try:
            with open(config_path, "r") as config_file:
                config = json.load(config_file)
        except FileNotFoundError:
            print(f"Configuration file not found: {config_path}")
            print("Copy config-example.json to config.json and fill in your settings.")
            sys.exit(1)
        except json.JSONDecodeError as e:
            print(f"Configuration file contains invalid JSON: {e}")
            sys.exit(1)

        api_token = config['api-token']
        snapshot_name = config['snapshot-name']
        label_selector = config['label-selector']

        try:
            keep_last_default = int(config['keep-last'])
        except (ValueError, KeyError):
            print("Invalid or missing 'keep-last' value in config.json: must be a positive integer.")
            sys.exit(1)

        if 'request-timeout' in config:
            try:
                request_timeout = int(config['request-timeout'])
            except ValueError:
                pass  # use default

        run()
        sys.exit(exit_code)
