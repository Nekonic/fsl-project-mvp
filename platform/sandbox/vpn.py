from __future__ import annotations

import base64
import ipaddress
import json
import os
import secrets
import selectors
import socket
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from cr.config import VpnConfig, configured, site_name
from sandbox import targets

KALI_PORT = 51820
MTU = 1360
KEEPALIVE = 25
PORT_MAP = "ports.json"
CONTROL = "relay.sock"
MAP_CHANGED = b"map"
FIELD = 2 ** 255 - 19
A24 = 121665
BASE_POINT = (9).to_bytes(32, "little")
DATAGRAM = 65535
CLIENT_IDLE_SECONDS = 2 * KEEPALIVE


@dataclass(frozen=True)
class KeyPair:
    private: str
    public: str


@dataclass(frozen=True)
class Profile:
    private_key: str
    address: str
    server_public_key: str
    endpoint: str
    allowed: tuple[str, ...]


def _scalar_mult(scalar: bytes, point: bytes) -> bytes:
    clamped = bytearray(scalar)
    clamped[0] &= 248
    clamped[31] &= 127
    clamped[31] |= 64
    k = int.from_bytes(clamped, "little")
    x1 = int.from_bytes(point, "little") & ((1 << 255) - 1)
    x2, z2, x3, z3, swap = 1, 0, x1, 1, 0
    for bit_index in reversed(range(255)):
        bit = (k >> bit_index) & 1
        if swap ^ bit:
            x2, x3, z2, z3 = x3, x2, z3, z2
        swap = bit
        a, b = (x2 + z2) % FIELD, (x2 - z2) % FIELD
        aa, bb = a * a % FIELD, b * b % FIELD
        e = (aa - bb) % FIELD
        c, d = (x3 + z3) % FIELD, (x3 - z3) % FIELD
        da, cb = d * a % FIELD, c * b % FIELD
        x3 = (da + cb) ** 2 % FIELD
        z3 = x1 * (da - cb) ** 2 % FIELD
        x2 = aa * bb % FIELD
        z2 = e * (aa + A24 * e) % FIELD
    if swap:
        x2, z2 = x3, z3
    return (x2 * pow(z2, FIELD - 2, FIELD) % FIELD).to_bytes(32, "little")


def public_key(private: str) -> str:
    return base64.b64encode(_scalar_mult(base64.b64decode(private), BASE_POINT)).decode()


def key_pair() -> KeyPair:
    raw = bytearray(secrets.token_bytes(32))
    raw[0] &= 248
    raw[31] &= 127
    raw[31] |= 64
    private = base64.b64encode(bytes(raw)).decode()
    return KeyPair(private=private, public=public_key(private))


def ports(config: VpnConfig) -> range:
    return range(config.first_port, config.last_port + 1)


def address_for(port: int, config: VpnConfig) -> str:
    network = ipaddress.ip_network(config.network)
    return str(network.network_address + 2 + (port - config.first_port))


def kali_address(config: VpnConfig) -> str:
    return str(ipaddress.ip_network(config.network).network_address + 1)


def kali_interface(config: VpnConfig) -> str:
    return f"{kali_address(config)}/{ipaddress.ip_network(config.network).prefixlen}"


def wargame_targets(source: Path) -> dict[str, tuple[str, ...]]:
    found: dict[str, tuple[str, ...]] = {}
    for wargame, definition in targets.definitions(source).items():
        outside = {port.lan for port in definition.ports if port.origins}
        way_in = definition.filling("edge").name
        found[wargame] = tuple(port.address for port in definition.ports
                               if port.device == way_in and port.lan in outside and port.address)
    return found


def target_addresses(source: Path) -> tuple[str, ...]:
    held = {address for addresses in wargame_targets(source).values() for address in addresses}
    return tuple(sorted(held, key=ipaddress.ip_address))


def target_urls(source: Path, domain: str) -> tuple[tuple[str, str], ...]:
    return tuple((wargame, f"https://{site_name(wargame, domain)}/" if domain else f"https://{address}/")
                 for wargame, addresses in wargame_targets(source).items()
                 for address in (addresses[:1] if domain else addresses))


def profile_text(profile: Profile) -> str:
    allowed = ", ".join(f"{address}/32" for address in profile.allowed)
    return (
        "[Interface]\n"
        f"PrivateKey = {profile.private_key}\n"
        f"Address = {profile.address}/32\n"
        f"MTU = {MTU}\n"
        "\n"
        "[Peer]\n"
        f"PublicKey = {profile.server_public_key}\n"
        f"Endpoint = {profile.endpoint}\n"
        f"AllowedIPs = {allowed}\n"
        f"PersistentKeepalive = {KEEPALIVE}\n"
    )


def profile_for(private_key: str, port: int, server_public_key: str, host: str, source: Path,
                config: VpnConfig) -> Profile:
    return Profile(private_key=private_key, address=address_for(port, config), server_public_key=server_public_key,
                   endpoint=f"{host}:{port}", allowed=(*target_addresses(source), kali_address(config)))


def map_path(config: VpnConfig) -> Path:
    return Path(config.directory) / PORT_MAP


def control_path(config: VpnConfig) -> Path:
    return Path(config.directory) / CONTROL


def tell_relay(config: VpnConfig) -> None:
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as telling:
        try:
            telling.sendto(MAP_CHANGED, str(control_path(config)))
        except OSError:
            return


def write_port_map(attached: dict[int, str], config: VpnConfig) -> None:
    folder = Path(config.directory)
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=folder, delete=False, suffix=".tmp") as written:
        json.dump({str(port): address for port, address in sorted(attached.items())}, written)
    os.replace(written.name, map_path(config))
    tell_relay(config)


def read_port_map(config: VpnConfig) -> dict[int, str]:
    try:
        held = json.loads(map_path(config).read_text())
    except (OSError, ValueError):
        return {}
    return {int(port): str(address) for port, address in held.items() if int(port) in ports(config)}


class Relay:
    def __init__(self, config: VpnConfig):
        self.config = config
        self.selector = selectors.DefaultSelector()
        self.legs: dict[int, tuple[socket.socket, socket.socket, str]] = {}
        self.clients: dict[int, tuple] = {}
        self.heard: dict[int, float] = {}
        self.control: socket.socket | None = None

    def open_control(self) -> None:
        path = control_path(self.config)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.unlink(missing_ok=True)
        control = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        control.bind(str(path))
        control.setblocking(False)
        self.selector.register(control, selectors.EVENT_READ, (0, CONTROL))
        self.control = control

    def shut(self) -> None:
        for port in list(self.legs):
            self.close(port)
        if self.control is not None:
            self.selector.unregister(self.control)
            self.control.close()
            self.control = None
            control_path(self.config).unlink(missing_ok=True)

    def open(self, port: int, kali: str) -> None:
        listening = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        listening.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listening.bind(("0.0.0.0", port))
        upstream = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        upstream.connect((kali, KALI_PORT))
        listening.setblocking(False)
        upstream.setblocking(False)
        self.selector.register(listening, selectors.EVENT_READ, (port, "in"))
        self.selector.register(upstream, selectors.EVENT_READ, (port, "out"))
        self.legs[port] = (listening, upstream, kali)

    def close(self, port: int) -> None:
        listening, upstream, _ = self.legs.pop(port)
        self.clients.pop(port, None)
        self.heard.pop(port, None)
        for leg in (listening, upstream):
            self.selector.unregister(leg)
            leg.close()

    def follow(self, wanted: dict[int, str]) -> None:
        for port in [port for port, leg in self.legs.items() if wanted.get(port) != leg[2]]:
            self.close(port)
        for port, kali in wanted.items():
            if port not in self.legs:
                try:
                    self.open(port, kali)
                except OSError as failed:
                    print(f"vpn relay: port {port} to {kali}: {failed}", file=sys.stderr, flush=True)

    def reload(self) -> None:
        self.follow(read_port_map(self.config))

    def told(self) -> None:
        while True:
            try:
                self.control.recv(DATAGRAM)
            except (BlockingIOError, InterruptedError):
                break
        self.reload()

    def heard_from(self, port: int, sender: tuple, now: float) -> None:
        held = self.clients.get(port)
        if held is None or held == sender or now - self.heard.get(port, 0.0) > CLIENT_IDLE_SECONDS:
            self.clients[port] = sender
        if self.clients[port] == sender:
            self.heard[port] = now

    def pass_on(self, port: int, direction: str) -> None:
        listening, upstream, _ = self.legs[port]
        try:
            if direction == "in":
                datagram, sender = listening.recvfrom(DATAGRAM)
                self.heard_from(port, sender, time.monotonic())
                upstream.send(datagram)
            else:
                datagram = upstream.recv(DATAGRAM)
                if port in self.clients:
                    listening.sendto(datagram, self.clients[port])
        except OSError:
            return

    def step(self, timeout: float | None = None) -> None:
        for ready, _ in self.selector.select(timeout):
            port, direction = ready.data
            if direction == CONTROL:
                self.told()
            elif port in self.legs:
                self.pass_on(port, direction)

    def serve(self) -> None:
        self.open_control()
        self.reload()
        while True:
            self.step()


def relay(config: VpnConfig | None = None) -> None:
    Relay(config or configured().vpn).serve()
