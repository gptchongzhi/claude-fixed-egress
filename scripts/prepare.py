#!/usr/bin/env python3
"""Prepare an isolated Mihomo route and guard configuration in a new directory."""

import argparse
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path


def public_ip(value):
    if not isinstance(value, str):
        raise ValueError("expected an IPv4 or IPv6 address")
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        raise ValueError("expected an IPv4 or IPv6 address") from None
    if not address.is_global or address.is_multicast or getattr(address, "scope_id", None):
        raise ValueError("expected a public unicast exit IP")
    return str(address)


def port(value):
    if type(value) is not int or not 1 <= value <= 65535:
        raise ValueError("expected a TCP port from 1 to 65535")
    return value


def check_windows_acl(path):
    script = r"""
$ErrorActionPreference = 'Stop'
$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$trusted = @($user, 'S-1-5-18', 'S-1-5-32-544')
$path = $env:CLAUDE_EGRESS_ACL_PATH
$item = Get-Item -LiteralPath $path -Force
if ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) { exit 1 }
$acl = Get-Acl -LiteralPath $path
$raw = [System.Security.AccessControl.RawSecurityDescriptor]::new($acl.GetSecurityDescriptorBinaryForm(), 0)
if ($null -eq $raw.DiscretionaryAcl -or $raw.Owner.Value -notin $trusted) { exit 1 }
$hasUserAllow = $false
foreach ($entry in $raw.DiscretionaryAcl) {
    if ($entry.AceType -eq [System.Security.AccessControl.AceType]::AccessDenied) { continue }
    if ($entry.AceType -ne [System.Security.AccessControl.AceType]::AccessAllowed) { exit 1 }
    $sid = $entry.SecurityIdentifier.Value
    if ($sid -notin $trusted) { exit 1 }
    if ($sid -eq $user -and -not ($entry.AceFlags -band
            [System.Security.AccessControl.AceFlags]::InheritOnly)) {
        $hasUserAllow = $true
    }
}
if (-not $hasUserAllow) { exit 1 }
exit 0
"""
    powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / (
        "System32/WindowsPowerShell/v1.0/powershell.exe"
    )
    try:
        result = subprocess.run(
            [str(powershell), "-NoProfile", "-NonInteractive", "-Command", script],
            env={**os.environ, "CLAUDE_EGRESS_ACL_PATH": str(path.absolute())},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("unable to verify the Windows ACL") from None
    if result.returncode:
        raise ValueError("use a private Windows NTFS path accessible only to this user, SYSTEM and Administrators")


def read_endpoint(path, expected):
    if sys.platform == "win32":
        check_windows_acl(path)
    with path.open(encoding="utf-8-sig") as stream:
        if sys.platform != "win32" and os.fstat(stream.fileno()).st_mode & 0o077:
            raise ValueError("endpoint registry must be private (chmod 600)")
        registry = json.load(stream)
    if not isinstance(registry, dict) or not isinstance(registry.get(expected), dict):
        raise ValueError("the requested exit has no authorized endpoint in the registry")
    return registry[expected]


def make_configs(endpoint, expected, front, back, chain, chain_protocol="http"):
    port(front)
    port(back)
    if chain is not None:
        port(chain)
    ports = [p for p in (front, back, chain) if p is not None]
    if len(set(ports)) != len(ports):
        raise ValueError("guard, backend and first hop must use distinct ports")

    protocol = endpoint.get("protocol")
    if protocol not in ("http", "https", "socks5"):
        raise ValueError("proxy protocol must be http, https or socks5")
    server = endpoint.get("server", expected)
    if not isinstance(server, str) or not re.fullmatch(r"[0-9A-Za-z.:-]+", server):
        raise ValueError("invalid proxy server")
    try:
        ipaddress.ip_address(server)
    except ValueError:
        if ":" in server:
            raise ValueError("invalid proxy server") from None

    fixed = {
        "name": "fixed-exit", "type": "http" if protocol == "https" else protocol,
        "server": server, "port": port(endpoint.get("port")),
    }
    if protocol == "socks5":
        fixed["udp"] = False
    if protocol == "https":
        fixed.update({"tls": True, "skip-cert-verify": False})
        sni = endpoint.get("sni")
        if sni is not None:
            if not isinstance(sni, str) or not re.fullmatch(r"[A-Za-z0-9.-]+", sni):
                raise ValueError("invalid TLS server name")
            fixed["sni"] = sni

    if "username" in endpoint or "password" in endpoint:
        for field in ("username", "password"):
            value = endpoint.get(field)
            if not isinstance(value, str) or not value or any(ord(c) < 32 or ord(c) == 127 for c in value):
                raise ValueError("proxy authentication must contain both username and password")
            fixed[field] = value

    proxies = [fixed]
    if chain is not None:
        first_hop = {
            "name": "first-hop", "type": chain_protocol, "server": "127.0.0.1", "port": chain
        }
        if chain_protocol == "socks5":
            first_hop["udp"] = False
        proxies.insert(0, first_hop)
        fixed["dialer-proxy"] = "first-hop"
    mihomo = {
        "port": back, "allow-lan": False, "bind-address": "127.0.0.1",
        "mode": "rule", "log-level": "warning", "tun": {"enable": False},
        "dns": {"enable": False}, "proxies": proxies, "rules": ["MATCH,fixed-exit"],
    }
    guard = {"expected_ip": expected, "listen_port": front, "upstream_port": back}
    return mihomo, guard


def stage(directory, mihomo, guard):
    if sys.platform == "win32":
        check_windows_acl(directory.parent)
    directory.mkdir(mode=0o700)
    try:
        if sys.platform == "win32":
            check_windows_acl(directory)
        for name, config in (("mihomo.yaml", mihomo), ("guard.json", guard)):
            path = directory / name
            path.touch(mode=0o600, exist_ok=False)
            if sys.platform == "win32":
                check_windows_acl(path)
            path.write_text(json.dumps(config, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except BaseException:
        shutil.rmtree(directory)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ip", required=True, help="Expected public exit IP")
    parser.add_argument("--registry", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="New, unused output directory")
    parser.add_argument("--listen-port", type=int, default=17898)
    parser.add_argument("--upstream-port", type=int, default=17981)
    parser.add_argument("--first-hop-port", type=int)
    parser.add_argument("--first-hop-protocol", choices=("http", "socks5"), default="http")
    args = parser.parse_args()
    try:
        expected = public_ip(args.ip)
        endpoint = read_endpoint(args.registry, expected)
        config = make_configs(
            endpoint, expected, args.listen_port, args.upstream_port, args.first_hop_port, args.first_hop_protocol
        )
        stage(args.out, *config)
    except json.JSONDecodeError:
        sys.exit("Endpoint registry is not valid JSON")
    except ValueError as error:
        sys.exit(str(error))
    except OSError as error:
        sys.exit(error.strerror or "Unable to read the registry or write the staging directory")
    print(f"Staged exit {expected}; no live service changed")


if __name__ == "__main__":
    main()
