#!/usr/bin/env python3
"""
randombot.py - Send random, non-repeating Meshtastic messages
with quiet hours (default 03:00-08:00) and randomized intervals.
"""

import argparse
import hashlib
import json
import logging
import math
import os
import random
import sys
import time
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

import yaml
from meshtastic.serial_interface import SerialInterface
from meshtastic.tcp_interface import TCPInterface

MAX_PAYLOAD_BYTES = 233


class ConfigError(Exception):
    """Raised when configuration is missing or invalid."""


class StateError(Exception):
    """Raised when persisted state is invalid."""


def setup_logging(log_file: str) -> logging.Logger:
    logger = logging.getLogger("randombot")
    logger.setLevel(logging.INFO)
    if logger.handlers:
        return logger

    Path(log_file).parent.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")

    file_handler = RotatingFileHandler(
        log_file, maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)
    return logger


def load_yaml(path: str) -> dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"Could not read config '{path}': {exc}") from exc

    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ConfigError(f"Config '{path}' must contain a YAML mapping.")
    return data


def load_state(path: str) -> dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {"sent_hashes": [], "next_send_at": 0}
    except (json.JSONDecodeError, OSError) as exc:
        raise StateError(f"Could not read state '{path}': {exc}") from exc

    if not isinstance(data, dict):
        raise StateError(f"State '{path}' must contain a JSON object.")

    if "hosts" in data:
        hosts = data["hosts"]
        if not isinstance(hosts, dict):
            raise StateError(f"State '{path}' contains invalid hosts.")
        for name, host_state in hosts.items():
            validate_host_state(path, name, host_state)
        last_host = data.get("last_host")
        if last_host is not None and (
            not isinstance(last_host, str) or not last_host
        ):
            raise StateError(f"State '{path}' contains invalid last_host.")
        return {"hosts": hosts, "last_host": last_host}

    validate_host_state(path, "legacy", data)
    return {
        "sent_hashes": data.get("sent_hashes", []),
        "next_send_at": data.get("next_send_at", 0),
    }


def validate_host_state(path: str, name: str, state: Any) -> None:
    if not isinstance(state, dict):
        raise StateError(f"State '{path}' host '{name}' must be a JSON object.")

    sent_hashes = state.get("sent_hashes", [])
    next_send_at = state.get("next_send_at", 0)
    if not isinstance(sent_hashes, list) or not all(
        isinstance(value, str) and len(value) == 16
        and all(character in "0123456789abcdef" for character in value)
        for value in sent_hashes
    ):
        raise StateError(f"State '{path}' host '{name}' contains invalid sent_hashes.")
    if isinstance(next_send_at, bool) or not isinstance(next_send_at, int) or next_send_at < 0:
        raise StateError(f"State '{path}' host '{name}' contains invalid next_send_at.")


def save_state(path: str, state: dict[str, Any]) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp_path, tmp_path.removesuffix(".tmp"))


def msg_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def is_quiet_hour(now: datetime, start_hour: int, end_hour: int) -> bool:
    hour = now.hour
    if start_hour < end_hour:
        return start_hour <= hour < end_hour
    # Handles overnight ranges like 22 -> 6
    return hour >= start_hour or hour < end_hour


def pick_next_message(
    messages: list[str], state: dict[str, Any], cycle: bool, logger: logging.Logger
) -> tuple[str, str] | None:
    if not messages:
        logger.warning("No messages configured in config.yaml.")
        return None

    sent = set(state.get("sent_hashes", []))
    candidates = [(m, msg_hash(m)) for m in messages if msg_hash(m) not in sent]

    if not candidates:
        if not cycle:
            logger.info("All configured messages have been sent once. Exiting.")
            return None
        logger.info("All messages sent; resetting cycle.")
        state["sent_hashes"] = []
        candidates = [(m, msg_hash(m)) for m in messages]

    return random.choice(candidates)


def connect_interface(mesh_cfg: dict[str, Any]):
    host = mesh_cfg.get("host")
    serial_port = mesh_cfg.get("serial_port")
    if host and serial_port:
        raise ValueError("Configure only one of 'host' or 'serial_port', not both.")
    if serial_port:
        return SerialInterface(devPath=serial_port)
    if host:
        return TCPInterface(hostname=host)
    raise ValueError("Missing meshtastic 'host' or 'serial_port' in config.yaml.")


def send_message(
    mesh_cfg: dict[str, Any], text: str, hold_seconds: int, logger: logging.Logger
) -> None:
    channel_index = int(mesh_cfg.get("channel_index", 0))
    iface = None
    try:
        logger.info("Connecting to Meshtastic node...")
        iface = connect_interface(mesh_cfg)
        iface.sendText(text, channelIndex=channel_index)
        logger.info("Message sent to channel %d (%d UTF-8 bytes).", channel_index, len(text.encode("utf-8")))
        time.sleep(hold_seconds)
    finally:
        if iface is not None:
            iface.close()


def schedule_next_send(min_hours: float, max_hours: float) -> int:
    if (
        not math.isfinite(min_hours)
        or not math.isfinite(max_hours)
        or min_hours < 0
        or max_hours < min_hours
    ):
        raise ValueError("Schedule interval values must be finite and 0 <= min <= max.")
    delay_seconds = random.uniform(min_hours * 3600, max_hours * 3600)
    return int(time.time() + delay_seconds)


def get_mapping(config: dict[str, Any], key: str) -> dict[str, Any]:
    value = config.get(key, {})
    if not isinstance(value, dict):
        raise ConfigError(f"Config section '{key}' must be a YAML mapping.")
    return value


def get_bool(mapping: dict[str, Any], key: str, default: bool) -> bool:
    value = mapping.get(key, default)
    if not isinstance(value, bool):
        raise ConfigError(f"Config '{key}' must be true or false.")
    return value


def get_int(
    mapping: dict[str, Any],
    key: str,
    default: int,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    value = mapping.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"Config '{key}' must be an integer.")
    if minimum is not None and value < minimum:
        raise ConfigError(f"Config '{key}' must be at least {minimum}.")
    if maximum is not None and value > maximum:
        raise ConfigError(f"Config '{key}' must be at most {maximum}.")
    return value


def get_number(
    mapping: dict[str, Any],
    key: str,
    default: float,
    minimum: float | None = None,
) -> float:
    value = mapping.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"Config '{key}' must be a number.")
    result = float(value)
    if not math.isfinite(result):
        raise ConfigError(f"Config '{key}' must be finite.")
    if minimum is not None and result < minimum:
        raise ConfigError(f"Config '{key}' must be at least {minimum}.")
    return result


def get_host_configs(
    config: dict[str, Any], messages: list[str]
) -> list[dict[str, Any]]:
    mesh_cfg = get_mapping(config, "meshtastic")
    hosts = mesh_cfg.get("hosts")

    if "hosts" not in mesh_cfg:
        host_cfg = dict(mesh_cfg)
        host_cfg["name"] = "default"
        host_cfg["messages"] = messages
        return [validate_host_config(host_cfg, "meshtastic")]

    if not isinstance(hosts, list) or not hosts:
        raise ConfigError("Config 'meshtastic.hosts' must be a non-empty list.")

    host_configs = []
    names = set()
    for index, host_cfg in enumerate(hosts):
        section = f"meshtastic.hosts[{index}]"
        if not isinstance(host_cfg, dict):
            raise ConfigError(f"Config '{section}' must be a YAML mapping.")
        validated = validate_host_config(host_cfg, section)
        name = validated["name"]
        if name in names:
            raise ConfigError(f"Config host name '{name}' is duplicated.")
        names.add(name)
        host_configs.append(validated)
    return host_configs


def validate_host_config(host_cfg: dict[str, Any], section: str) -> dict[str, Any]:
    name = host_cfg.get("name")
    if not isinstance(name, str) or not name:
        raise ConfigError(f"Config '{section}.name' must be a non-empty string.")

    host = host_cfg.get("host")
    serial_port = host_cfg.get("serial_port")
    if host is not None and not isinstance(host, str):
        raise ConfigError(f"Config '{section}.host' must be a string.")
    if serial_port is not None and not isinstance(serial_port, str):
        raise ConfigError(f"Config '{section}.serial_port' must be a string.")
    if bool(host) == bool(serial_port):
        raise ConfigError(
            f"Configure exactly one of '{section}.host' or "
            f"'{section}.serial_port'."
        )

    channel_index = get_int(host_cfg, "channel_index", 0, 0, 7)
    host_messages = host_cfg.get("messages")
    if not isinstance(host_messages, list) or not all(
        isinstance(message, str) and message for message in host_messages
    ):
        raise ConfigError(
            f"Config '{section}.messages' must be a list of non-empty strings."
        )

    return {
        "name": name,
        "host": host,
        "serial_port": serial_port,
        "channel_index": channel_index,
        "messages": host_messages,
    }


def order_hosts(
    host_configs: list[dict[str, Any]], last_host: str | None
) -> list[dict[str, Any]]:
    if len(host_configs) == 1 or last_host is None:
        return host_configs

    names = [host_cfg["name"] for host_cfg in host_configs]
    if last_host not in names:
        return host_configs

    last_index = names.index(last_host)
    return host_configs[last_index + 1 :] + host_configs[:last_index]


def main() -> int:
    parser = argparse.ArgumentParser(description="Randomized non-repeating Meshtastic message bot")
    parser.add_argument("--config", default="/opt/randombot/config.yaml", help="Path to config.yaml")
    parser.add_argument("--dry-run", action="store_true", help="Print selected message without sending or updating state")
    parser.add_argument("--force", action="store_true", help="Ignore quiet hours and next_send_at schedule")
    args = parser.parse_args()

    try:
        cfg = load_yaml(args.config)
        logging_cfg = get_mapping(cfg, "logging")
        schedule_cfg = get_mapping(cfg, "schedule")
        behavior_cfg = get_mapping(cfg, "behavior")

        log_file = logging_cfg.get("file", "/var/log/randombot.log")
        state_file = cfg.get("state_file", "/opt/randombot/state.json")
        if not isinstance(log_file, str) or not log_file:
            raise ConfigError("Config 'logging.file' must be a non-empty string.")
        if not isinstance(state_file, str) or not state_file:
            raise ConfigError("Config 'state_file' must be a non-empty string.")

        quiet_start = get_int(schedule_cfg, "quiet_start_hour", 3, 0, 23)
        quiet_end = get_int(schedule_cfg, "quiet_end_hour", 8, 0, 23)
        if quiet_start == quiet_end:
            raise ConfigError("Config quiet hours must have different start and end hours.")
        min_hours = get_number(schedule_cfg, "min_interval_hours", 3, 0)
        max_hours = get_number(schedule_cfg, "max_interval_hours", 9, 0)
        if max_hours < min_hours:
            raise ConfigError("Config max_interval_hours must be >= min_interval_hours.")

        cycle = get_bool(behavior_cfg, "cycle_when_empty", False)
        hold_seconds = get_int(behavior_cfg, "hold_seconds", 3, 0)
        dry_run = args.dry_run or get_bool(behavior_cfg, "dry_run", False)

        messages = cfg.get("messages", [])
        if not isinstance(messages, list) or not all(
            isinstance(message, str) and message for message in messages
        ):
            raise ConfigError("Config 'messages' must be a list of non-empty strings.")

        host_configs = get_host_configs(cfg, messages)

        logger = setup_logging(log_file)
        persisted_state = load_state(state_file)
    except (ConfigError, StateError, OSError, ValueError) as exc:
        print(f"randombot: {exc}", file=sys.stderr)
        return 2

    now = datetime.now()
    now_ts = int(time.time())
    if not args.force and is_quiet_hour(now, quiet_start, quiet_end):
        logger.info("Quiet hours (%02d:00-%02d:00). Skipping.", quiet_start, quiet_end)
        return 0

    if "hosts" in persisted_state:
        state = persisted_state
    elif len(host_configs) == 1:
        state = {
            "hosts": {
                host_configs[0]["name"]: {
                    "sent_hashes": persisted_state["sent_hashes"],
                    "next_send_at": persisted_state["next_send_at"],
                }
            },
            "last_host": None,
        }
    else:
        state = {"hosts": {}, "last_host": None}

    had_payload_error = False
    had_send_error = False
    selected_any = False
    for host_cfg in order_hosts(host_configs, state.get("last_host")):
        name = host_cfg["name"]
        host_state = state["hosts"].setdefault(
            name, {"sent_hashes": [], "next_send_at": 0}
        )
        host_messages = host_cfg["messages"]

        if not args.force:
            next_send_at = host_state["next_send_at"]
            if now_ts < next_send_at:
                remaining_min = (next_send_at - now_ts) // 60
                logger.info(
                    "[%s] Not due yet (next window at %s, ~%d min remaining). Skipping.",
                    name,
                    datetime.fromtimestamp(next_send_at).strftime("%Y-%m-%d %H:%M:%S"),
                    remaining_min,
                )
                continue

        picked = pick_next_message(host_messages, host_state, cycle, logger)
        if picked is None:
            continue
        chosen, h = picked
        selected_any = True

        byte_len = len(chosen.encode("utf-8"))
        if byte_len > MAX_PAYLOAD_BYTES:
            logger.error(
                "[%s] Selected message exceeds %d UTF-8 bytes (%d bytes). Aborting.",
                name,
                MAX_PAYLOAD_BYTES,
                byte_len,
            )
            had_payload_error = True
            break

        if dry_run:
            print(f"--- DRY RUN [{name}] ({byte_len}/{MAX_PAYLOAD_BYTES} bytes) ---")
            print(chosen)
            sent = set(host_state["sent_hashes"])
            remaining = sum(
                1 for message in host_messages if msg_hash(message) not in sent
            ) - 1
            print(f"Remaining after send: {remaining}")
            break

        try:
            send_message(host_cfg, chosen, hold_seconds, logger)
            host_state["sent_hashes"].append(h)
            host_state["next_send_at"] = schedule_next_send(min_hours, max_hours)
            state["last_host"] = name
            save_state(state_file, state)
        except (OSError, ValueError) as exc:
            logger.error("[%s] Send or state update failed: %s", name, exc)
            had_send_error = True
            break

        logger.info(
            "[%s] Sent: %s | Next send eligible at: %s | Sent count: %d/%d",
            name,
            h,
            datetime.fromtimestamp(host_state["next_send_at"]).strftime(
                "%Y-%m-%d %H:%M:%S"
            ),
            len(host_state["sent_hashes"]),
            len(host_messages),
        )
        break

    if had_send_error:
        return 2
    if had_payload_error:
        return 1
    if dry_run and not selected_any:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())