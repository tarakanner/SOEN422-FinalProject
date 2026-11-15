"""Local development only. Production uses the provider's WSGI server."""

import os
import socket
import subprocess

from . import create_app


def lan_addresses():
    addresses = set()
    try:
        addresses.update(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    # macOS often resolves the hostname to loopback; read configured interfaces too.
    try:
        output = subprocess.check_output(["ifconfig"], text=True, stderr=subprocess.DEVNULL)
        for line in output.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0] == "inet":
                addresses.add(parts[1])
    except (OSError, subprocess.SubprocessError):
        pass
    return sorted(ip for ip in addresses if not ip.startswith("127."))


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5050"))
    print(f"\nLaptop: http://localhost:{port}", flush=True)
    for address in lan_addresses():
        print(f"Same-network phone (mock mode): http://{address}:{port}", flush=True)
    print("Phone geolocation needs trusted HTTPS. Ctrl+C stops the server.\n", flush=True)
    create_app().run(host="0.0.0.0", port=port, debug=False, use_reloader=False)
