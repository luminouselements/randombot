# RandomBot

RandomBot selects a random, non-repeating message and sends it to a Meshtastic
node over TCP or USB serial. It supports quiet hours, randomized send intervals,
an optional cycle mode, dry runs, and atomic state persistence.

## Requirements

- Python 3.10 or newer
- A Meshtastic node reachable over TCP or USB serial
- A configured Meshtastic channel

Install dependencies in a virtual environment:

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

## Configuration

Copy `config.example.yaml` to `config.yaml`, then edit it:

```powershell
Copy-Item config.example.yaml config.yaml
```

`config.yaml` is intentionally ignored by Git. Keep node addresses, channel
selection, and custom message text local.

Example configuration:

```yaml
meshtastic:
  hosts:
    - name: home-node
      host: meshtastic.local
      channel_index: 0
      messages:
        - "Example message for the home node"
        - "Another home-node message"

    - name: remote-node
      host: 192.168.50.46
      channel_index: 3
      messages:
        - "Example message for the remote node"
        - "Another remote-node message"

schedule:
  quiet_start_hour: 3
  quiet_end_hour: 8
  min_interval_hours: 3
  max_interval_hours: 9

behavior:
  cycle_when_empty: false
  dry_run: false
  hold_seconds: 3

logging:
  file: /var/log/randombot.log

state_file: /opt/randombot/state.json

```

The main settings are:

- `meshtastic.hosts`: A list of hosts. Each entry needs a unique `name`, one of
  `host` or `serial_port`, a `channel_index`, and its own `messages` list.
- `host`: TCP hostname or address. Set this or `serial_port`, not both.
- `serial_port`: USB serial device path.
- `channel_index`: Meshtastic channel index, from 0 through 7.
- `messages`: Non-empty strings for that host. Each message must fit in 233
  UTF-8 bytes.
- `schedule.quiet_start_hour` / `quiet_end_hour`: Local-hour quiet window.
- `schedule.min_interval_hours` / `max_interval_hours`: Random interval bounds.
- `behavior.cycle_when_empty`: Reuse messages after all have been sent.
- `behavior.dry_run`: Print selections without sending or updating state.
- `behavior.hold_seconds`: Delay after send before closing the interface.
- `logging.file`: Rotating log destination.
- `state_file`: JSON state destination.

The older single-host format remains supported:

```yaml
meshtastic:
  host: meshtastic.local
  channel_index: 0

messages:
  - "Example message one"
  - "Example message two"
```

## Usage

Run a dry run with a local config:

```powershell
python randombot.py --config config.yaml --dry-run
```

Send one eligible message:

```powershell
python randombot.py --config config.yaml
```

Ignore quiet hours and the persisted schedule:

```powershell
python randombot.py --config config.yaml --force
```

The script exits with:

- `0` when a message is sent or the bot skips because it is not due
- `1` when the selected message exceeds the payload limit
- `2` when configuration or persisted state is invalid

For scheduled operation, invoke the script with an absolute `--config` path and
use the same Python environment every time. The script is designed for one
invocation per scheduled run; it does not run a long-lived loop. When multiple
hosts are configured, each invocation sends to only one host and alternates
from the previous host recorded in `state_file`.

## 🥋RandomBot — Schedule (*/15 8-23,0-2 * * *): At every 15th minute past every hour from 8 through 23 and every hour from 0 through 2.

```cron
*/15 8-23,0-2 * * * /usr/bin/flock -w 45 /tmp/meshtastic-node.lock /usr/bin/timeout 60 /usr/bin/python3 /scripts/randombot/randombot.py --config /scripts/randombot/config.yaml >/dev/null 2>>/scripts/logs/randombot-cron.log
```

## State and logging

State is stored in `state_file`. With multiple hosts, each host has its own
message hashes and next eligible send time, plus a `last_host` value that
controls alternation. Invalid or unreadable state aborts the run instead of
silently resetting it, preventing accidental re-sends.

Logs use rotation and do not include selected message text. Review log and
configuration permissions before running as a service.

## License

RandomBot is licensed under the [GNU General Public License v3.0 only](LICENSE).
