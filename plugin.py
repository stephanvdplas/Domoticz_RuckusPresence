# Ruckus Presence for Domoticz - version 0.3.0
# Authors: Stephan van der Plas & Microsoft Copilot
# Requires Python 3.12 and aioruckus 0.49 on this Windows installation.
"""
<plugin key="RuckusPresence" name="Ruckus Presence" author="Stephan van der Plas &amp; Microsoft Copilot" version="0.3.0">
    <description>
        <h2>Ruckus Unleashed aanwezigheid</h2>
        <p>Personen: een per regel, naam;mac;idx. Gebruik een bestaande Domoticz schakelaar-idx.</p>
        <p>Schrijfmodus start uit veiligheid UIT. Zet expliciet op Actief na controle.</p>
    </description>
    <params>
        <param field="Address" label="Unleashed controller IP" width="200px" required="true" default="192.168.1.1"/>
        <param field="Username" label="Ruckus gebruikersnaam" width="180px" required="true" default="admin"/>
        <param field="Password" label="Ruckus wachtwoord" width="250px" required="true" password="true"/>
        <param field="Mode1" label="Personen (naam;MAC;IDX, een per regel)" width="600px" type="textarea" required="true"/>
        <param field="Mode2" label="Polling (seconden)" width="80px" default="5"/>
        <param field="Mode3" label="Afwezig na aantal controles" width="80px" default="12"/>
        <param field="Mode4" label="Schakelaar aansturing" width="200px">
            <options>
                <option label="Testmodus (geen wijzigingen)" value="test" default="true"/>
                <option label="Actief (schakelaars bijwerken)" value="active"/>
            </options>
        </param>
        <param field="Mode5" label="Lokale Domoticz URL (leeg = localhost)" width="300px"/>
        <param field="Mode6" label="thuis.json bijwerken" width="240px">
            <options>
                <option label="Uit" value="off" default="true"/>
                <option label="Test (alleen loggen)" value="test"/>
                <option label="Actief (bestand bijwerken)" value="active"/>
            </options>
        </param>
    </params>
</plugin>
"""

import asyncio
import queue
import re
import threading
import urllib.parse
import urllib.request
import json
import os
import shutil
import tempfile
from datetime import datetime

import Domoticz
from aioruckus import AjaxSession

JSON_PATH = r'C:\inetpub\wwwroot\thuis.json'

MAC_RE = re.compile(r"^(?:[0-9a-f]{2}:){5}[0-9a-f]{2}$")


def parse_people(text):
    people = []
    names, macs, idxs = set(), set(), set()
    # A single input field can contain either newlines or | separators.
    for number, line in enumerate(text.replace('\r', '\n').replace('|', '\n').split('\n'), 1):
        line = line.strip()
        if not line:
            continue
        parts = [part.strip() for part in line.split(';')]
        if len(parts) not in (2, 3):
            raise ValueError('Personenregel {}: gebruik naam;MAC;IDX'.format(number))
        name, mac = parts[:2]
        mac = mac.lower().replace('-', ':')
        if not name or not MAC_RE.fullmatch(mac):
            raise ValueError('Personenregel {}: ongeldige naam of MAC'.format(number))
        idx = None
        if len(parts) == 3 and parts[2]:
            if not parts[2].isdigit() or int(parts[2]) < 1:
                raise ValueError('Personenregel {}: IDX moet positief getal zijn'.format(number))
            idx = int(parts[2])
        if name.lower() in names or mac in macs or (idx is not None and idx in idxs):
            raise ValueError('Dubbele naam, MAC of IDX op personenregel {}'.format(number))
        names.add(name.lower()); macs.add(mac)
        if idx is not None:
            idxs.add(idx)
        people.append({'name': name, 'mac': mac, 'idx': idx, 'misses': 0, 'last': None, 'json_pending': None})
    if not people:
        raise ValueError('Geen personen geconfigureerd')
    return people


class BasePlugin:
    def __init__(self):
        self.stop_event = threading.Event()
        self.thread = None
        self.messages = queue.Queue()
        self.people = []
        self.active = False
        self.json_mode = "off"

    def log(self, message, error=False):
        self.messages.put((message, error))

    def onStart(self):
        try:
            self.people = parse_people(Parameters.get('Mode1', ''))
            self.interval = int(Parameters.get('Mode2') or '5')
            self.threshold = int(Parameters.get('Mode3') or '12')
            if not 2 <= self.interval <= 3600 or not 1 <= self.threshold <= 10000:
                raise ValueError('Polling moet 2..3600 zijn en afwezig teller 1..10000')
            mode = (Parameters.get('Mode4') or 'test').lower()
            if mode not in ('test', 'active'):
                raise ValueError('Ongeldige schakelmodus')
            self.active = mode == 'active'
            self.json_mode = (Parameters.get('Mode6') or 'off').lower()
            if self.json_mode not in ('off', 'test', 'active'):
                raise ValueError('Ongeldige thuis.json-modus')
            self.url = (Parameters.get('Mode5') or 'http://127.0.0.1:8080').strip().rstrip('/')
            parsed_url = urllib.parse.urlsplit(self.url)
            if parsed_url.scheme != 'http' or parsed_url.hostname not in ('127.0.0.1', 'localhost') or parsed_url.username or parsed_url.password or parsed_url.path not in ('', '/'):
                raise ValueError('Gebruik als Domoticz URL http://127.0.0.1:8080 (lokale HTTP API)')
            self.ip = (Parameters.get('Address') or '').strip()
            self.username = (Parameters.get('Username') or '').strip()
            self.password = Parameters.get('Password') or ''
            if not self.ip or not self.username or not self.password:
                raise ValueError('Ruckus IP, gebruikersnaam en wachtwoord zijn verplicht')
            if self.active and any(p['idx'] is None for p in self.people):
                raise ValueError('Actieve modus vereist een IDX voor iedere persoon')
            if self.json_mode != 'off':
                self.read_json_validate()
            Domoticz.Heartbeat(1)
            self.stop_event.clear()
            self.thread = threading.Thread(target=self.worker, name='RuckusPresencePoll', daemon=False)
            self.thread.start()
            Domoticz.Log('Versie 0.3.0 gestart (Stephan van der Plas & Microsoft Copilot): {} personen; {}s; {} controles; switches {}; thuis.json {}'.format(len(self.people), self.interval, self.threshold, 'ACTIEF' if self.active else 'TEST', self.json_mode.upper()))
        except Exception as exc:
            Domoticz.Error('Configuratiefout; monitoring niet gestart: {}'.format(exc))

    def onHeartbeat(self):
        while True:
            try:
                msg, error = self.messages.get_nowait()
            except queue.Empty:
                break
            (Domoticz.Error if error else Domoticz.Log)(msg)

    def onStop(self):
        self.stop_event.set()
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=20)
            if self.thread.is_alive():
                Domoticz.Error('Worker is niet gestopt binnen 20s; controleer Ruckus connectiviteit')
        self.onHeartbeat()
        Domoticz.Log('Ruckus Presence gestopt')

    def api_request(self, params):
        # Only local Domoticz API; no credentials or MAC list sent to another host.
        url = self.url + '/json.htm?' + urllib.parse.urlencode(params)
        with urllib.request.urlopen(url, timeout=4) as response:
            data = json.load(response)
        if data.get('status') != 'OK':
            raise RuntimeError('Domoticz API status: {}'.format(data.get('status', 'onbekend')))
        return data

    def switch_state(self, idx):
        data = self.api_request({'type': 'command', 'param': 'getdevices', 'rid': str(idx)})
        matches = [item for item in data.get('result', []) if str(item.get('idx')) == str(idx)]
        if len(matches) != 1:
            raise RuntimeError('IDX {} niet gevonden'.format(idx))
        status = matches[0].get('Status', matches[0].get('Data'))
        if status not in ('On', 'Off'):
            raise RuntimeError('IDX {} heeft onverwachte status {}'.format(idx, status))
        return status

    def set_switch(self, person, desired):
        idx = person['idx']
        if idx is None:
            self.log('[TEST] {} -> {} (geen IDX opgegeven)'.format(person['name'], desired))
            return True
        if not self.active:
            self.log('[TEST] {} -> {} (IDX {})'.format(person['name'], desired, idx))
            return True
        try:
            current = self.switch_state(idx)
            if current == desired:
                return True
            self.api_request({'type': 'command', 'param': 'switchlight', 'idx': str(idx), 'switchcmd': desired})
            self.log('[ACTIEF] {} -> {} (IDX {})'.format(person['name'], desired, idx))
            return True
        except Exception as exc:
            self.log('Domoticz-update mislukt voor {} (IDX {}): {}'.format(person['name'], idx, exc), True)
            return False

    def read_json_validate(self):
        with open(JSON_PATH, 'r', encoding='utf-8-sig') as handle:
            document = json.load(handle)
        if not isinstance(document, dict) or not isinstance(document.get('items'), list):
            raise ValueError('thuis.json moet items-lijst bevatten')
        names = {}
        for entry in document['items']:
            if not isinstance(entry, dict) or not isinstance(entry.get('name'), str):
                raise ValueError('Ongeldig item in thuis.json')
            name = entry['name'].strip().casefold()
            if not name or name in names or not all(k in entry for k in ('icon', 'aanwezig', 'lastUpdate')):
                raise ValueError('Dubbele naam of ontbrekende velden in thuis.json')
            names[name] = entry
        missing = [person['name'] for person in self.people if person['name'].casefold() not in names]
        if missing:
            raise ValueError('Ontbrekende namen in thuis.json: {}'.format(', '.join(missing)))
        return document, names

    def update_home_json(self, person, desired):
        if self.json_mode == 'off':
            return True
        if self.json_mode == 'test':
            self.log('[JSON TEST] {} -> {} (geen bestand gewijzigd)'.format(person['name'], desired))
            return True
        temp_path = None
        try:
            document, names = self.read_json_validate()
            entry = names[person['name'].casefold()]
            icon = 'fa-home' if desired == 'On' else 'fa-person-walking'
            description = 'is thuis sinds' if desired == 'On' else 'is weg sinds'
            if entry['icon'] == icon and entry['aanwezig'] == description:
                return True  # Geen timestamp wijziging bij een reeds overeenkomende status.
            # Eenmalige, onveranderde veiligheidskopie.
            backup_dir = os.path.join(os.environ.get('PROGRAMDATA', r'C:\ProgramData'), 'RuckusPresence')
            os.makedirs(backup_dir, exist_ok=True)
            backup = os.path.join(backup_dir, 'thuis.json.bak')
            if not os.path.exists(backup):
                shutil.copy2(JSON_PATH, backup)
            entry['icon'] = icon
            entry['aanwezig'] = description
            entry['lastUpdate'] = datetime.now().strftime('%m-%d-%Y %H:%M')
            folder = os.path.dirname(os.path.abspath(JSON_PATH))
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', newline='\n',
                                             dir=folder, prefix='.thuis_', suffix='.tmp',
                                             delete=False) as handle:
                temp_path = handle.name
                json.dump(document, handle, ensure_ascii=False, indent=4)
                handle.write('\n')
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, JSON_PATH)
            temp_path = None
            self.log('[JSON] {} -> {} ({})'.format(person['name'], desired, entry['lastUpdate']))
            return True
        except Exception as exc:
            self.log('thuis.json update mislukt voor {}: {}'.format(person['name'], exc), True)
            return False
        finally:
            if temp_path and os.path.exists(temp_path):
                try:
                    os.unlink(temp_path)
                except OSError:
                    pass

    async def poll_once(self):
        async with AjaxSession.async_create(self.ip, self.username, self.password) as session:
            return await session.api.get_active_clients()

    def worker(self):
        previously_error = False
        while not self.stop_event.is_set():
            try:
                clients = asyncio.run(asyncio.wait_for(self.poll_once(), timeout=12))
                if not isinstance(clients, (list, tuple)) or not clients:
                    raise RuntimeError('Geen geldige of lege clientlijst; controle wordt overgeslagen')
                macs = {str(c.get('mac', '')).lower() for c in clients if isinstance(c, dict)}
                if not macs:
                    raise RuntimeError('Clientlijst heeft geen MAC-adressen')
                if previously_error:
                    self.log('Ruckus-verbindingscontrole hersteld')
                    previously_error = False
                for person in self.people:
                    found = person['mac'] in macs
                    if found:
                        person['misses'] = 0
                        desired = 'On'
                    else:
                        person['misses'] += 1
                        desired = 'Off' if person['misses'] >= self.threshold else None
                    if desired is not None and desired != person['last']:
                        if self.set_switch(person, desired):
                            person['json_pending'] = desired if not self.update_home_json(person, desired) else None
                            person['last'] = desired
                    elif person['json_pending'] is not None and desired == person['last']:
                        if self.update_home_json(person, person['json_pending']):
                            person['json_pending'] = None
            except Exception as exc:
                if not previously_error:
                    self.log('Ruckus-query mislukt (tellers bevroren): {}'.format(exc), True)
                    previously_error = True
            self.stop_event.wait(self.interval)


_plugin = BasePlugin()

def onStart():
    _plugin.onStart()

def onStop():
    _plugin.onStop()

def onHeartbeat():
    _plugin.onHeartbeat()
